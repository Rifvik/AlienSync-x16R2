use crate::led_map::{DeviceKind, LedInfo};
use std::net::UdpSocket;

/// Zero-dependency UDP DDP (Distributed Display Protocol, default port 4048) emitter
/// for syncing external WLED desk LED strips in real time with AlienSync.
pub struct WledSync {
    socket: Option<UdpSocket>,
    seq: u8,
}

impl WledSync {
    pub fn new() -> Self {
        let socket = UdpSocket::bind("0.0.0.0:0").ok();
        if let Some(ref s) = socket {
            let _ = s.set_nonblocking(true);
        }
        Self { socket, seq: 1 }
    }

    pub fn send_frame(
        &mut self,
        host: &str,
        port: u16,
        frame: &[[u8; 3]],
        leds: &[LedInfo],
        brightness_pct: u8,
    ) {
        let Some(ref sock) = self.socket else {
            return;
        };
        if host.trim().is_empty() || frame.is_empty() {
            return;
        }

        // Sample 30 horizontal RGB stops from the keyboard/chassis perimeter for smooth desk strips
        const STRIP_LEDS: usize = 30;
        let br = brightness_pct.min(100) as f32 / 100.0;
        let mut payload = Vec::with_capacity(10 + STRIP_LEDS * 3);

        // DDP 10-byte header: flags(PUSH|VER1=0x41), seq, data_type(RGB=0x01), id(1), offset(0), len
        self.seq = if self.seq >= 15 { 1 } else { self.seq + 1 };
        let data_len = (STRIP_LEDS * 3) as u16;
        payload.push(0x41);
        payload.push(self.seq);
        payload.push(0x01);
        payload.push(0x01);
        payload.extend_from_slice(&0u32.to_be_bytes());
        payload.extend_from_slice(&data_len.to_be_bytes());

        for s in 0..STRIP_LEDS {
            let target_u = s as f32 / (STRIP_LEDS - 1) as f32;
            let mut r_acc = 0.0f32;
            let mut g_acc = 0.0f32;
            let mut b_acc = 0.0f32;
            let mut w_acc = 0.0f32;
            for (i, led) in leds.iter().enumerate() {
                if i >= frame.len() {
                    break;
                }
                if led.device_kind == DeviceKind::Chassis || led.v <= 0.35 {
                    let dist = (led.u - target_u).abs();
                    let w = (-dist * dist * 42.0).exp();
                    r_acc += frame[i][0] as f32 * w;
                    g_acc += frame[i][1] as f32 * w;
                    b_acc += frame[i][2] as f32 * w;
                    w_acc += w;
                }
            }
            let d = w_acc.max(1e-4);
            payload.push(((r_acc / d) * br).clamp(0.0, 255.0) as u8);
            payload.push(((g_acc / d) * br).clamp(0.0, 255.0) as u8);
            payload.push(((b_acc / d) * br).clamp(0.0, 255.0) as u8);
        }

        let addr = format!("{}:{port}", host.trim());
        let _ = sock.send_to(&payload, &addr);
    }
}

impl Default for WledSync {
    fn default() -> Self {
        Self::new()
    }
}
