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
use std::time::{Duration, Instant, SystemTime};

const PYTHON: &str = "/usr/local/bin/python3";

/// The guard folder. `DISK_GUARD_DIR` overrides the default.
pub fn guard_dir() -> PathBuf {
    std::env::var_os("DISK_GUARD_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            dirs::home_dir()
                .unwrap_or_default()
                .join("Documents/rik-code/projects/disk-doctor/guard")
        })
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
    run_program(Path::new(PYTHON), &full, stdin, limit_for(args), what.trim())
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
    fn limits_fit_the_command() {
        assert_eq!(limit_for(&["config", "--json"]), Duration::from_secs(20));
        assert_eq!(limit_for(&["catalog", "--json"]), Duration::from_secs(180));
        assert_eq!(limit_for(&["policy", "--json"]), Duration::from_secs(180));
        assert_eq!(limit_for(&["manual-clean", "--json"]), Duration::from_secs(1800));
        assert_eq!(limit_for(&["veto", "--json"]), Duration::from_secs(60));
    }
}
