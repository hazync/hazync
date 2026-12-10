//! The one guest API item batch_ecdsa_ovm.rs uses (env::log), on the host. Every line is also kept, so a test can read
//! what the guest logged (`take_log`).
pub mod guest {
    pub mod env {
        pub static LOG: std::sync::Mutex<Vec<String>> = std::sync::Mutex::new(Vec::new());
        pub fn log(s: &str) {
            eprintln!("{s}");
            LOG.lock().unwrap_or_else(|e| e.into_inner()).push(s.to_string());
        }
        pub fn take_log() -> Vec<String> { std::mem::take(&mut *LOG.lock().unwrap_or_else(|e| e.into_inner())) }
    }
}
