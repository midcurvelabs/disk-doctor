use crate::{disk, guard, history, pipeline};
use serde_json::Value;
use std::process::Command;
use tauri::Emitter;

/// Runs a blocking guard call off the async runtime.
async fn blocking<T, F>(f: F) -> Result<T, String>
where
    F: FnOnce() -> Result<T, String> + Send + 'static,
    T: Send + 'static,
{
    tokio::task::spawn_blocking(f).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn pipeline_scan() -> Result<pipeline::Scan, String> {
    tokio::task::spawn_blocking(pipeline::scan)
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())
}

/// Runs the selected Pipeline rules. Emits `pipeline-progress` while it works.
#[tauri::command]
pub async fn pipeline_run(
    app: tauri::AppHandle,
    ids: Vec<String>,
    dry_run: bool,
) -> Result<pipeline::RunResult, String> {
    tokio::task::spawn_blocking(move || {
        let mut last = std::time::Instant::now() - std::time::Duration::from_secs(1);
        pipeline::run(&ids, dry_run, &mut |p| {
            // Throttle UI events to ~10 per second.
            if last.elapsed().as_millis() >= 100 {
                last = std::time::Instant::now();
                let _ = app.emit("pipeline-progress", p);
            }
        })
    })
    .await
    .map_err(|e| e.to_string())?
    .map_err(|e| e.to_string())
}

/// The warn-under line is the guard's `threshold_gb`; this writes it through `config-set`.
#[tauri::command]
pub async fn pipeline_set_threshold(gb: u64) -> Result<(), String> {
    blocking(move || guard::set_config("threshold_gb", &Value::from(gb)).map(|_| ())).await
}

/// Opens pipeline.json in the default text editor.
#[tauri::command]
pub fn pipeline_edit_rules() -> Result<(), String> {
    pipeline::load_config().map_err(|e| e.to_string())?;
    let path = pipeline::config_path().map_err(|e| e.to_string())?;
    Command::new("open")
        .arg("-t")
        .arg(&path)
        .spawn()
        .map_err(|e| e.to_string())?;
    Ok(())
}

/// Empties the Trash so offloaded and trashed pipeline files actually free space.
#[tauri::command]
pub async fn empty_trash() -> Result<u64, String> {
    tokio::task::spawn_blocking(pipeline::empty_trash)
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn disk_status() -> disk::DiskStatus {
    disk::status()
}

/// Scans the guard's catalog. With `ids`, only those categories (the window scans the slow
/// script categories in a second call so the rest shows first); without, all of them.
#[tauri::command]
pub async fn scan_all(ids: Option<Vec<String>>) -> Result<Vec<Value>, String> {
    blocking(move || {
        let ids = ids.unwrap_or_default();
        let mut args: Vec<&str> = vec!["catalog", "--json"];
        args.extend(ids.iter().map(String::as_str));
        let doc = guard::run_json("disk_guard.py", &args, None)?;
        doc.get("categories")
            .and_then(Value::as_array)
            .cloned()
            .ok_or_else(|| "the guard's catalog answer has no \"categories\" list".to_string())
    })
    .await
}

#[tauri::command]
pub async fn scan_one(id: String) -> Result<Value, String> {
    blocking(move || {
        let doc = guard::run_json("disk_guard.py", &["catalog", "--json", &id], None)?;
        doc.get("categories")
            .and_then(Value::as_array)
            .and_then(|l| l.first())
            .cloned()
            .ok_or_else(|| format!("the guard does not know a category called {id}"))
    })
    .await
}

/// One button press: the guard cleans the named categories (its protections apply), then history is recorded.
#[tauri::command]
pub async fn clean(ids: Vec<String>, dry_run: bool) -> Result<Value, String> {
    blocking(move || {
        let mut args: Vec<&str> = vec!["manual-clean", "--json"];
        if dry_run {
            args.push("--dry-run");
        }
        args.extend(ids.iter().map(String::as_str));
        let doc = guard::run_json("disk_guard.py", &args, None)?;
        if !dry_run {
            let recovered = doc.get("recovered_bytes").and_then(Value::as_u64).unwrap_or(0);
            let _ = history::record(&ids, recovered);
        }
        Ok(doc)
    })
    .await
}

/// The guard's `status.json` plus `age_s`. With the bundled guard (a download, no launchd job)
/// a missing or old state is measured first; with a source checkout this only reads the file.
#[tauri::command]
pub async fn guard_status() -> Result<Value, String> {
    blocking(|| {
        guard::refresh_state_if_stale(guard::BUNDLED_STATE_MAX_AGE_S);
        guard::read_status()
    })
    .await
}

/// Asks the guard for a fresh check (`disk_guard.py line`), then returns the state.
#[tauri::command]
pub async fn guard_refresh() -> Result<Value, String> {
    blocking(|| {
        let out = guard::run_raw("disk_guard.py", &["line"], None)?;
        if out.code != 0 {
            return Err(guard::error_text(&out));
        }
        guard::read_status()
    })
    .await
}

#[tauri::command]
pub async fn guard_config() -> Result<Value, String> {
    blocking(|| guard::run_json("disk_guard.py", &["config", "--json"], None)).await
}

/// `value` is any JSON value; the guard validates the key and the range.
#[tauri::command]
pub async fn guard_set_config(key: String, value: Value) -> Result<Value, String> {
    blocking(move || guard::set_config(&key, &value)).await
}

/// The one override (27 Nov 2026): heavy jobs go through for `minutes`, with Rik's reason; `minutes` = 0 turns it off.
/// The guard logs both, and its disk floor still holds.
#[tauri::command]
pub async fn guard_override(minutes: u32, why: String) -> Result<Value, String> {
    blocking(move || {
        if minutes == 0 {
            guard::run_json("guard.py", &["override", "off", "--json", "--by", "Rik in Disk Doctor"], None)
        } else {
            let m = minutes.to_string();
            guard::run_json("guard.py", &["override", &m, "--why", &why, "--json", "--by", "Rik in Disk Doctor"], None)
        }
    })
    .await
}

/// The storage policy's dry run (`disk_guard.py policy --json`): per tier what would go, what is held and why.
#[tauri::command]
pub async fn guard_policy() -> Result<Value, String> {
    blocking(|| guard::run_json("disk_guard.py", &["policy", "--json"], None)).await
}

/// Stops one background tree by its root pid. The guard refuses anything protected or connected.
#[tauri::command]
pub async fn guard_stop(pid: u32) -> Result<Value, String> {
    blocking(move || guard::run_json("guard.py", &["stop-pid", &pid.to_string(), "--json"], None)).await
}

#[tauri::command]
pub fn history() -> Vec<history::CleanRecord> {
    history::load()
}

#[tauri::command]
pub fn open_in_finder(path: String) -> Result<(), String> {
    Command::new("open")
        .arg("-R")
        .arg(&path)
        .spawn()
        .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
pub fn open_activity_monitor() -> Result<(), String> {
    Command::new("open")
        .args(["-a", "Activity Monitor"])
        .spawn()
        .map_err(|e| e.to_string())?;
    Ok(())
}
