//! The one guest API item batch_ecdsa_ovm.rs uses (env::log), on the host: lines go to a buffer the fuzz reads back
//! (the collect pass parses the BATCHREC lines from it, as the host parses the guest's log).
pub mod guest {
    pub mod env {
        use std::sync::Mutex;
        pub static LOG: Mutex<String> = Mutex::new(String::new());
        pub fn log(s: &str) { let mut l = LOG.lock().unwrap(); l.push_str(s); l.push('\n'); }
        pub fn take() -> String { core::mem::take(&mut *LOG.lock().unwrap()) }
    }
}
