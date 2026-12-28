use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use rustfft::{num_complex::Complex, FftPlanner};
use serde::Serialize;
use std::f32::consts::PI;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::thread::{self, JoinHandle};
use std::time::Duration;

pub const NUM_BANDS: usize = 16;
const FFT_SIZE: usize = 1024;

#[derive(Debug, Clone, Serialize)]
pub struct AudioSnapshot {
    pub available: bool,
    pub device_name: String,
    pub bands: [f32; NUM_BANDS],
    pub bass: f32,
    pub mid: f32,
    pub treble: f32,
    pub rms: f32,
    pub beat: bool,
    pub beat_strength: f32,
}

impl Default for AudioSnapshot {
    fn default() -> Self {
        Self {
            available: false,
            device_name: "No loopback device".to_string(),
            bands: [0.0; NUM_BANDS],
            bass: 0.0,
            mid: 0.0,
            treble: 0.0,
            rms: 0.0,
            beat: false,
            beat_strength: 0.0,
        }
    }
}

struct RingAudio {
    samples: Vec<f32>,
    write_pos: usize,
}

impl RingAudio {
    fn new() -> Self {
        Self {
            samples: vec![0.0; FFT_SIZE * 2],
            write_pos: 0,
        }
    }

    fn push_mono(&mut self, s: f32) {
        let len = self.samples.len();
        self.samples[self.write_pos] = s;
        self.write_pos = (self.write_pos + 1) % len;
    }

    fn copy_latest(&self, out: &mut [f32; FFT_SIZE]) {
        let len = self.samples.len();
        let start = (self.write_pos + len - FFT_SIZE) % len;
        for (i, slot) in out.iter_mut().enumerate() {
            *slot = self.samples[(start + i) % len];
        }
    }
}

pub struct AudioEngine {
    snapshot: Arc<Mutex<AudioSnapshot>>,
    stop_flag: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
}

impl AudioEngine {
    pub fn start() -> Self {
        let snapshot = Arc::new(Mutex::new(AudioSnapshot::default()));
        let stop_flag = Arc::new(AtomicBool::new(false));
        let snap_clone = Arc::clone(&snapshot);
        let stop_clone = Arc::clone(&stop_flag);

        let worker = thread::Builder::new()
            .name("aliensync-wasapi-audio".to_string())
            .spawn(move || run_audio_loop(snap_clone, stop_clone))
            .ok();

        Self {
            snapshot,
            stop_flag,
            worker,
        }
    }

    pub fn snapshot(&self) -> AudioSnapshot {
        self.snapshot
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default()
    }
}

impl Drop for AudioEngine {
    fn drop(&mut self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        if let Some(h) = self.worker.take() {
            let _ = h.join();
        }
    }
}

fn run_audio_loop(snapshot: Arc<Mutex<AudioSnapshot>>, stop_flag: Arc<AtomicBool>) {
    let host = cpal::default_host();
    // On Windows WASAPI, building an input stream on the default OUTPUT device opens a loopback stream!
    let device = match host.default_output_device() {
        Some(d) => d,
        None => return,
    };
    let dev_name = device
        .name()
        .unwrap_or_else(|_| "Windows Audio Loopback".to_string());

    let supported = match device.default_output_config() {
        Ok(c) => c,
        Err(_) => return,
    };
    let channels = supported.channels() as usize;
    let sample_rate = supported.sample_rate().0;
    let sample_format = supported.sample_format();
    let config: cpal::StreamConfig = supported.into();

    let ring = Arc::new(Mutex::new(RingAudio::new()));
    let ring_cb = Arc::clone(&ring);

    let err_fn = |_err| {};
    let stream_res = match sample_format {
        cpal::SampleFormat::F32 => device.build_input_stream(
            &config,
            move |data: &[f32], _| {
                if let Ok(mut r) = ring_cb.lock() {
                    for frame in data.chunks(channels.max(1)) {
                        let mono: f32 = frame.iter().copied().sum::<f32>() / frame.len() as f32;
                        r.push_mono(mono);
                    }
                }
            },
            err_fn,
            None,
        ),
        cpal::SampleFormat::I16 => device.build_input_stream(
            &config,
            move |data: &[i16], _| {
                if let Ok(mut r) = ring_cb.lock() {
                    for frame in data.chunks(channels.max(1)) {
                        let mono: f32 = frame
                            .iter()
                            .map(|&v| v as f32 / i16::MAX as f32)
                            .sum::<f32>()
                            / frame.len() as f32;
                        r.push_mono(mono);
                    }
                }
            },
            err_fn,
            None,
        ),
        cpal::SampleFormat::U16 => device.build_input_stream(
            &config,
            move |data: &[u16], _| {
                if let Ok(mut r) = ring_cb.lock() {
                    for frame in data.chunks(channels.max(1)) {
                        let mono: f32 = frame
                            .iter()
                            .map(|&v| (v as f32 / u16::MAX as f32) * 2.0 - 1.0)
                            .sum::<f32>()
                            / frame.len() as f32;
                        r.push_mono(mono);
                    }
                }
            },
            err_fn,
            None,
        ),
        _ => return,
    };

    let stream = match stream_res {
        Ok(s) => s,
        Err(_) => return,
    };
    if stream.play().is_err() {
        return;
    }

    if let Ok(mut g) = snapshot.lock() {
        g.available = true;
        g.device_name = dev_name.clone();
    }

    // Precompute Hann window + FFT plan + log-spaced frequency band edges (32 Hz .. 14 kHz)
    let mut planner = FftPlanner::<f32>::new();
    let fft = planner.plan_fft_forward(FFT_SIZE);
    let hann: Vec<f32> = (0..FFT_SIZE)
        .map(|i| 0.5 * (1.0 - (2.0 * PI * i as f32 / (FFT_SIZE - 1) as f32).cos()))
        .collect();

    let nyquist = (sample_rate as f32 * 0.5).max(8000.0);
    let f_min = 35.0f32;
    let f_max = 14000.0f32.min(nyquist * 0.92);
    let mut band_bins = [(1usize, 2usize); NUM_BANDS];
    for (b, slot) in band_bins.iter_mut().enumerate() {
        let t0 = b as f32 / NUM_BANDS as f32;
        let t1 = (b + 1) as f32 / NUM_BANDS as f32;
        let freq0 = f_min * (f_max / f_min).powf(t0);
        let freq1 = f_min * (f_max / f_min).powf(t1);
        let bin0 = ((freq0 / nyquist) * (FFT_SIZE / 2) as f32).floor() as usize;
        let bin1 = ((freq1 / nyquist) * (FFT_SIZE / 2) as f32).ceil() as usize;
        *slot = (bin0.clamp(1, FFT_SIZE / 2 - 2), bin1.clamp(bin0 + 1, FFT_SIZE / 2 - 1));
    }

    let mut time_buf = [0.0f32; FFT_SIZE];
    let mut fft_buf = vec![Complex::new(0.0f32, 0.0); FFT_SIZE];
    let mut prev_mags = vec![0.0f32; FFT_SIZE / 2];
    let mut smooth_bands = [0.0f32; NUM_BANDS];
    let mut agc_peak = 0.08f32;
    let mut flux_ema = 0.02f32;
    let mut beat_cooldown = 0u32;

    while !stop_flag.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(16)); // ~60 Hz DSP cadence

        if let Ok(r) = ring.lock() {
            r.copy_latest(&mut time_buf);
        }

        // RMS + Hann windowed FFT input
        let mut sq_sum = 0.0f32;
        for i in 0..FFT_SIZE {
            let s = time_buf[i];
            sq_sum += s * s;
            fft_buf[i] = Complex::new(s * hann[i], 0.0);
        }
        let rms = (sq_sum / FFT_SIZE as f32).sqrt();

        fft.process(&mut fft_buf);

        let inv_n = 2.0 / FFT_SIZE as f32;
        let mut raw_bands = [0.0f32; NUM_BANDS];
        let mut flux = 0.0f32;

        for k in 1..(FFT_SIZE / 2) {
            let mag = fft_buf[k].norm() * inv_n;
            if k <= 48 {
                let d = (mag - prev_mags[k]).max(0.0);
                flux += d;
            }
            prev_mags[k] = mag;
        }

        let mut frame_max = 0.001f32;
        for (b, &(b0, b1)) in band_bins.iter().enumerate() {
            let sum: f32 = prev_mags[b0..b1].iter().sum();
            // Gentle perceptual tilt so highs aren't buried under sub-bass
            let tilt = 1.0 + (b as f32 / NUM_BANDS as f32) * 2.2;
            let avg = (sum / (b1 - b0).max(1) as f32) * tilt;
            let compressed = (avg * 14.0).ln_1p();
            raw_bands[b] = compressed;
            if compressed > frame_max {
                frame_max = compressed;
            }
        }

        // Adaptive Auto-Gain Control (fast attack, slow decay)
        if frame_max > agc_peak {
            agc_peak = agc_peak * 0.65 + frame_max * 0.35;
        } else {
            agc_peak = (agc_peak * 0.992).max(0.04);
        }

        for b in 0..NUM_BANDS {
            let norm = (raw_bands[b] / agc_peak.max(0.04)).clamp(0.0, 1.0);
            // Fast attack, smooth decay
            if norm > smooth_bands[b] {
                smooth_bands[b] = smooth_bands[b] * 0.25 + norm * 0.75;
            } else {
                smooth_bands[b] = smooth_bands[b] * 0.78 + norm * 0.22;
            }
        }

        let bass = (smooth_bands[0] + smooth_bands[1] + smooth_bands[2] + smooth_bands[3]) * 0.25;
        let mid = (smooth_bands[4..11].iter().sum::<f32>()) / 7.0;
        let treble = (smooth_bands[11..16].iter().sum::<f32>()) / 5.0;

        flux_ema = flux_ema * 0.88 + flux * 0.12;
        beat_cooldown = beat_cooldown.saturating_sub(1);
        let is_beat = rms > 0.006 && beat_cooldown == 0 && flux > (flux_ema * 1.65).max(0.025);
        let beat_strength = if is_beat {
            beat_cooldown = 8; // ~130ms minimum spacing
            ((flux / flux_ema.max(0.01)) * 0.45).clamp(0.4, 1.2)
        } else {
            0.0
        };

        if let Ok(mut g) = snapshot.lock() {
            g.available = true;
            g.bands = smooth_bands;
            g.bass = bass;
            g.mid = mid;
            g.treble = treble;
            g.rms = (rms * 4.5).clamp(0.0, 1.0);
            g.beat = is_beat;
            g.beat_strength = beat_strength;
        }
    }

    drop(stream);
}
