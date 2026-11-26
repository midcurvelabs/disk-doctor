//! The bridge to the machine guard (`guard/`, Python).
//!
//! The guard is the one engine: it owns the cleanup catalog, the limits, the
//! protections and the unattended runs. This app only asks it questions and
//! passes a button press on. Nothing here keeps its own list of paths, its own
//! threshold or its own watcher.

use serde_json::Value;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::SystemTime;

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

/// Runs `python3 -B <guard>/<script> <args>`, optionally feeding `stdin`.
pub fn run_raw(script: &str, args: &[&str], stdin: Option<&str>) -> Result<Output, String> {
    let path = guard_dir().join(script);
    let mut cmd = Command::new(PYTHON);
    cmd.arg("-B")
        .arg(&path)
        .args(args)
        .stdin(if stdin.is_some() { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("cannot start the guard ({}): {e}", path.display()))?;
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
    let out = child.wait_with_output().map_err(|e| format!("the guard did not finish: {e}"))?;
    if let Some(w) = writer {
        let _ = w.join();
    }
    Ok(Output {
        code: out.status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&out.stdout).to_string(),
        stderr: String::from_utf8_lossy(&out.stderr).to_string(),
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
}
