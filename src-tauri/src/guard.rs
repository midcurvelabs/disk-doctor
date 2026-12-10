//! The bridge to the machine guard (`guard/`, Python).
//!
//! The guard is the one engine: it owns the cleanup catalog, the limits, the
//! protections and the unattended runs. This app only asks it questions and
//! passes a button press on. Nothing here keeps its own list of paths, its own
//! threshold or its own watcher.

use serde_json::Value;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime};

/// Where Python 3 may live, in order of preference. The first one that exists runs the guard;
/// the last is the one macOS ships with the Xcode Command Line Tools.
const PYTHONS: [&str; 3] = ["/usr/local/bin/python3", "/opt/homebrew/bin/python3", "/usr/bin/python3"];

/// The first path of `candidates` that is a file, else the last one (so the error names a real place to look).
fn first_existing(candidates: &[&str]) -> PathBuf {
    candidates
        .iter()
        .map(Path::new)
        .find(|p| p.is_file())
        .unwrap_or_else(|| Path::new(candidates[candidates.len() - 1]))
        .to_path_buf()
}

/// The Python that runs the guard.
fn python() -> PathBuf {
    first_existing(&PYTHONS)
}

/// The guard folder of a source checkout, where the launchd guard also runs from.
fn source_guard_dir() -> PathBuf {
    dirs::home_dir()
        .unwrap_or_default()
        .join("Documents/rik-code/projects/disk-doctor/guard")
}

/// The guard folder. `DISK_GUARD_DIR` overrides the default.
pub fn guard_dir() -> PathBuf {
    std::env::var_os("DISK_GUARD_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(source_guard_dir)
}

/// Which guard this run talks to.
#[derive(Debug, PartialEq, Eq)]
pub enum GuardHome {
    /// `DISK_GUARD_DIR` is set: use it as given.
    Env,
    /// The source checkout (the folder the launchd guard runs from).
    Source,
    /// The copy inside the app bundle, for a Mac with no checkout.
    Bundled(PathBuf),
}

/// Picks the guard: the environment first, then a source checkout, then the copy inside the app.
/// With neither a checkout nor a bundled copy the answer stays `Source`, so the error names that folder.
pub fn pick_guard(env_set: bool, source: &Path, bundled: Option<&Path>) -> GuardHome {
    if env_set {
        return GuardHome::Env;
    }
    if source.join("disk_guard.py").is_file() {
        return GuardHome::Source;
    }
    match bundled {
        Some(b) if b.join("disk_guard.py").is_file() => GuardHome::Bundled(b.to_path_buf()),
        _ => GuardHome::Source,
    }
}

/// Called once at start, before any guard call. On a Mac with no source checkout the app
/// uses the guard copy in its own bundle (`bundled`), and keeps that guard's config in
/// Application Support, since the bundle must not be written to. Nothing in that config is
/// approved for unattended runs, and no launchd job is installed: every clean is a click.
/// On a Mac with the checkout nothing changes.
pub fn use_bundled_guard_if_needed(bundled: Option<PathBuf>) {
    let env_set = std::env::var_os("DISK_GUARD_DIR").is_some();
    if let GuardHome::Bundled(dir) = pick_guard(env_set, &source_guard_dir(), bundled.as_deref()) {
        BUNDLED.store(true, Ordering::Relaxed);
        std::env::set_var("DISK_GUARD_DIR", &dir);
        if std::env::var_os("DISK_GUARD_CONFIG").is_none() {
            if let Some(data) = dirs::data_dir() {
                std::env::set_var("DISK_GUARD_CONFIG", data.join("disk-doctor/guard-config.json"));
            }
        }
    }
}

/// True when this run uses the guard copy inside the app bundle.
static BUNDLED: AtomicBool = AtomicBool::new(false);
/// One state refresh at a time.
static REFRESH: Mutex<()> = Mutex::new(());

/// With the bundled guard the state file counts as old after this many seconds (the launchd guard writes every 2 minutes).
pub const BUNDLED_STATE_MAX_AGE_S: u64 = 120;

pub fn is_bundled() -> bool {
    BUNDLED.load(Ordering::Relaxed)
}

/// True when a state of this age (None: no state file) must be measured again.
fn state_is_stale(age_s: Option<u64>, max_age_s: u64) -> bool {
    age_s.map_or(true, |a| a > max_age_s)
}

/// With the bundled guard no launchd job writes the state file, so the app asks for a fresh
/// measurement (`disk_guard.py line`: it measures and writes the state, nothing else) when the
/// file is missing or older than `max_age_s`. With a source checkout this does nothing: there
/// the launchd guard is the only writer.
pub fn refresh_state_if_stale(max_age_s: u64) {
    if !is_bundled() {
        return;
    }
    let _one = REFRESH.lock();
    let age = read_status().ok().and_then(|s| s.get("age_s").and_then(Value::as_u64));
    if state_is_stale(age, max_age_s) {
        let _ = run_raw("disk_guard.py", &["line"], None);
    }
}

/// The guard's state folder. `DISK_GUARD_STATE` overrides the default.
pub fn state_dir() -> PathBuf {
    std::env::var_os("DISK_GUARD_STATE")
        .map(PathBuf::from)
        .unwrap_or_else(|| dirs::home_dir().unwrap_or_default().join(".local/state/disk-guard"))
}

pub struct Output {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
}

/// How long a guard call may take before the app gives up on it. A call that never
/// answers (macOS holding it behind the Documents access question, a stuck script)
/// would otherwise leave the window waiting forever.
fn limit_for(args: &[&str]) -> Duration {
    match args.first().copied() {
        // A clean of large caches is slow and must not be cut off half way.
        Some("manual-clean") => Duration::from_secs(30 * 60),
        // A full scan takes 16 to 49 s on a loaded Mac.
        Some("catalog") | Some("policy") => Duration::from_secs(180),
        Some("config") | Some("config-set") => Duration::from_secs(20),
        _ => Duration::from_secs(60),
    }
}

/// The message for a call that ran out of time. `what` names the command the app was waiting for.
fn timeout_text(what: &str, limit: Duration) -> String {
    format!(
        "the guard did not answer within {} s (waiting for: {what}). macOS may be asking Disk Doctor \
         for access to your Documents folder: press Allow in that dialog, then try again.",
        limit.as_secs()
    )
}

/// Runs `python3 -B <guard>/<script> <args>`, optionally feeding `stdin`, with the time limit for that command.
pub fn run_raw(script: &str, args: &[&str], stdin: Option<&str>) -> Result<Output, String> {
    let path = guard_dir().join(script);
    let path_text = path.to_string_lossy().to_string();
    let mut full: Vec<&str> = vec!["-B", &path_text];
    full.extend_from_slice(args);
    let what = format!("{script} {}", args.first().copied().unwrap_or(""));
    run_program(&python(), &full, stdin, limit_for(args), what.trim())
        .map_err(|e| if e.starts_with("cannot start") { format!("{e} ({})", path.display()) } else { e })
}

/// Runs one program to its end or to `limit`, whichever comes first. At the limit the
/// program is stopped and the error says what the app was waiting for.
fn run_program(program: &Path, args: &[&str], stdin: Option<&str>, limit: Duration, what: &str) -> Result<Output, String> {
    let mut cmd = Command::new(program);
    cmd.args(args)
        .stdin(if stdin.is_some() { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd.spawn().map_err(|e| format!("cannot start the guard: {e}"))?;
    // Write stdin on its own thread so a large path list cannot deadlock against the guard's output.
    let writer = stdin.map(|text| {
        let mut pipe = child.stdin.take();
        let text = text.to_string();
        std::thread::spawn(move || {
            if let Some(p) = pipe.as_mut() {
                let _ = p.write_all(text.as_bytes());
            }
            // Dropping the pipe closes it.
        })
    });
    // Read both pipes on their own threads, so the loop below is free to check the clock.
    let mut out_pipe = child.stdout.take();
    let mut err_pipe = child.stderr.take();
    let out_reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(p) = out_pipe.as_mut() {
            let _ = p.read_to_end(&mut buf);
        }
        buf
    });
    let err_reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(p) = err_pipe.as_mut() {
            let _ = p.read_to_end(&mut buf);
        }
        buf
    });
    let started = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if started.elapsed() >= limit {
                    let _ = child.kill();
                    let _ = child.wait();
                    // The reader threads end when the pipes close; they are not joined here.
                    return Err(timeout_text(what, limit));
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(e) => return Err(format!("the guard did not finish: {e}")),
        }
    };
    if let Some(w) = writer {
        let _ = w.join();
    }
    let stdout = out_reader.join().unwrap_or_default();
    let stderr = err_reader.join().unwrap_or_default();
    Ok(Output {
        code: status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&stdout).to_string(),
        stderr: String::from_utf8_lossy(&stderr).to_string(),
    })
}

/// The guard's error text from an output: the `{"error": ...}` document if there is one, else stderr, else the code.
pub fn error_text(out: &Output) -> String {
    if let Ok(v) = serde_json::from_str::<Value>(out.stdout.trim()) {
        if let Some(e) = v.get("error") {
            return e.as_str().map(str::to_string).unwrap_or_else(|| e.to_string());
        }
    }
    let err = out.stderr.trim();
    if !err.is_empty() {
        return err.lines().last().unwrap_or(err).to_string();
    }
    let so = out.stdout.trim();
    if !so.is_empty() {
        return so.lines().last().unwrap_or(so).to_string();
    }
    format!("the guard exited with code {}", out.code)
}

/// Turns an output into a JSON document, or the guard's error message.
pub fn parse_json(out: &Output) -> Result<Value, String> {
    if out.code != 0 {
        return Err(error_text(out));
    }
    let v: Value = serde_json::from_str(out.stdout.trim())
        .map_err(|e| format!("the guard printed something that is not JSON ({e})"))?;
    if let Some(e) = v.as_object().and_then(|o| o.get("error")) {
        return Err(e.as_str().map(str::to_string).unwrap_or_else(|| e.to_string()));
    }
    Ok(v)
}

/// Runs a guard command and parses its stdout as one JSON document.
pub fn run_json(script: &str, args: &[&str], stdin: Option<&str>) -> Result<Value, String> {
    parse_json(&run_raw(script, args, stdin)?)
}

/// `status.json` plus `age_s`, the seconds since the file changed.
pub fn read_status() -> Result<Value, String> {
    let path = state_dir().join("status.json");
    let text = std::fs::read_to_string(&path).map_err(|e| format!("no guard state yet ({}): {e}", path.display()))?;
    let mut v: Value = serde_json::from_str(&text).map_err(|e| format!("the guard state file is not JSON ({e})"))?;
    let age = std::fs::metadata(&path)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| SystemTime::now().duration_since(t).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);
    if let Some(o) = v.as_object_mut() {
        o.insert("age_s".into(), Value::from(age));
    }
    Ok(v)
}

/// The guard's `threshold_gb` through `config --json`.
pub fn threshold_gb() -> Result<u64, String> {
    let cfg = run_json("disk_guard.py", &["config", "--json"], None)?;
    cfg.pointer("/config/threshold_gb")
        .and_then(Value::as_f64)
        .map(|g| g.round() as u64)
        .ok_or_else(|| "the guard config has no threshold_gb".to_string())
}

/// Sets one editable key through `config-set KEY JSON`. Returns the new `config --json` document.
pub fn set_config(key: &str, value: &Value) -> Result<Value, String> {
    let json = serde_json::to_string(value).map_err(|e| e.to_string())?;
    run_json("disk_guard.py", &["config-set", key, &json], None)
}

/// One file the guard refuses to let the Pipeline remove.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Veto {
    pub path: String,
    pub why: String,
}

/// Sends file paths to `disk_guard.py veto --json` and returns what it names.
pub fn veto(paths: &[String]) -> Result<Vec<Veto>, String> {
    let body = paths.join("\n");
    let doc = run_json("disk_guard.py", &["veto", "--json"], Some(&body))?;
    let list = doc
        .get("vetoed")
        .and_then(Value::as_array)
        .ok_or_else(|| "the guard's veto answer has no \"vetoed\" list".to_string())?;
    Ok(list
        .iter()
        .filter_map(|v| {
            Some(Veto {
                path: v.get("path")?.as_str()?.to_string(),
                why: v.get("why").and_then(Value::as_str).unwrap_or("protected").to_string(),
            })
        })
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn error_document_becomes_an_error() {
        let out = Output { code: 2, stdout: "{\"error\": \"swap_limit_gb must be 1 to 64\"}\n".into(), stderr: String::new() };
        assert_eq!(parse_json(&out).unwrap_err(), "swap_limit_gb must be 1 to 64");
        let ok_but_error = Output { code: 0, stdout: "{\"error\": \"nope\"}".into(), stderr: String::new() };
        assert_eq!(parse_json(&ok_but_error).unwrap_err(), "nope");
        let fine = Output { code: 0, stdout: "{\"vetoed\": []}".into(), stderr: String::new() };
        assert!(parse_json(&fine).is_ok());
        let stderr_only = Output { code: 1, stdout: String::new(), stderr: "boom\n".into() };
        assert_eq!(parse_json(&stderr_only).unwrap_err(), "boom");
    }

    #[test]
    fn a_call_that_hangs_is_stopped_at_its_limit() {
        let started = Instant::now();
        let err = run_program(Path::new("/bin/sleep"), &["30"], None, Duration::from_millis(300), "disk_guard.py config")
            .err()
            .expect("a hanging call must be an error");
        assert!(started.elapsed() < Duration::from_secs(5), "the wait must end at the limit");
        assert!(err.contains("waiting for: disk_guard.py config"), "{err}");
        assert!(err.contains("Documents"), "{err}");
    }

    #[test]
    fn a_call_that_answers_in_time_keeps_its_output() {
        let out = run_program(Path::new("/bin/sh"), &["-c", "cat; echo err >&2; exit 3"], Some("hello"), Duration::from_secs(10), "test")
            .expect("the call finishes");
        assert_eq!(out.code, 3);
        assert_eq!(out.stdout, "hello");
        assert_eq!(out.stderr.trim(), "err");
    }

    #[test]
    fn the_guard_is_picked_env_first_then_checkout_then_bundle() {
        let tmp = std::env::temp_dir().join(format!("dd-pick-guard-{}", std::process::id()));
        let (source, bundled, empty) = (tmp.join("source"), tmp.join("bundled"), tmp.join("empty"));
        for d in [&source, &bundled, &empty] {
            std::fs::create_dir_all(d).unwrap();
        }
        std::fs::write(source.join("disk_guard.py"), "").unwrap();
        std::fs::write(bundled.join("disk_guard.py"), "").unwrap();
        // The environment wins over everything.
        assert_eq!(pick_guard(true, &source, Some(&bundled)), GuardHome::Env);
        // A checkout wins over the bundle: on the Mac that runs the launchd guard nothing changes.
        assert_eq!(pick_guard(false, &source, Some(&bundled)), GuardHome::Source);
        // No checkout: the copy inside the app.
        assert_eq!(pick_guard(false, &empty, Some(&bundled)), GuardHome::Bundled(bundled.clone()));
        // Neither: stay on the checkout path, so the error names it.
        assert_eq!(pick_guard(false, &empty, Some(&empty)), GuardHome::Source);
        assert_eq!(pick_guard(false, &empty, None), GuardHome::Source);
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn a_missing_or_old_state_is_stale() {
        assert!(state_is_stale(None, 120));
        assert!(state_is_stale(Some(121), 120));
        assert!(!state_is_stale(Some(120), 120));
        assert!(!state_is_stale(Some(0), 120));
        // Without the bundled guard the app never measures on its own.
        assert!(!is_bundled());
    }

    #[test]
    fn python_is_the_first_that_exists() {
        assert_eq!(first_existing(&["/no/such/python3", "/bin/sh", "/usr/bin/python3"]), PathBuf::from("/bin/sh"));
        assert_eq!(first_existing(&["/no/such/a", "/no/such/b"]), PathBuf::from("/no/such/b"));
    }

    #[test]
    fn limits_fit_the_command() {
        assert_eq!(limit_for(&["config", "--json"]), Duration::from_secs(20));
        assert_eq!(limit_for(&["catalog", "--json"]), Duration::from_secs(180));
        assert_eq!(limit_for(&["policy", "--json"]), Duration::from_secs(180));
        assert_eq!(limit_for(&["manual-clean", "--json"]), Duration::from_secs(1800));
        assert_eq!(limit_for(&["veto", "--json"]), Duration::from_secs(60));
    }
}
