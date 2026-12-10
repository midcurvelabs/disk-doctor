mod commands;
mod disk;
pub mod guard;
mod history;
pub mod pipeline;

use std::time::Duration;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Emitter, Manager,
};

/// The state file counts as stale after this many seconds.
const STALE_AFTER_S: u64 = 600;

/// Tray title from the guard's `status.json` value: free GB rounded, then ` !` when low,
/// ` ×` when heavy jobs are being refused, ` ?` when the state is stale or missing.
/// With no state, `fallback_gb` (from `df`) gives the number.
fn tray_title(status: Option<&serde_json::Value>, fallback_gb: f64) -> String {
    let Some(s) = status else {
        return format!("{fallback_gb:.0} GB ?");
    };
    let gb = s.get("free_gb").and_then(|v| v.as_f64()).unwrap_or(fallback_gb);
    let mut title = format!("{gb:.0} GB");
    if s.get("low").and_then(|v| v.as_bool()).unwrap_or(false) {
        title.push_str(" !");
    }
    if s.get("blockers").and_then(|v| v.as_array()).map_or(false, |b| !b.is_empty()) {
        title.push_str(" \u{00d7}");
    }
    if s.get("age_s").and_then(|v| v.as_u64()).unwrap_or(u64::MAX) > STALE_AFTER_S {
        title.push_str(" ?");
    }
    title
}

/// Shows the main window and brings it to the front.
fn show_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            commands::disk_status,
            commands::guard_status,
            commands::guard_refresh,
            commands::guard_config,
            commands::guard_set_config,
            commands::guard_stop,
            commands::guard_override,
            commands::guard_policy,
            commands::scan_all,
            commands::scan_one,
            commands::clean,
            commands::history,
            commands::open_in_finder,
            commands::open_activity_monitor,
            commands::pipeline_scan,
            commands::pipeline_run,
            commands::pipeline_set_threshold,
            commands::pipeline_edit_rules,
            commands::empty_trash,
        ])
        .setup(|app| {
            // A download has no source checkout: then the guard copy inside the bundle is used.
            guard::use_bundled_guard_if_needed(app.path().resource_dir().ok().map(|d| d.join("guard")));

            // Build the tray menu.
            let show_item = MenuItem::with_id(app, "show", "Show Disk Doctor", true, None::<&str>)?;
            let scan_item = MenuItem::with_id(app, "scan", "Re-scan", true, None::<&str>)?;
            let sep = tauri::menu::PredefinedMenuItem::separator(app)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &scan_item, &sep, &quit_item])?;

            // Tray icon, uses the default app icon for v1; custom icon is P1.
            let icon = tauri::include_image!("icons/icon.png");

            let tray = TrayIconBuilder::with_id("main-tray")
                .icon(icon)
                .icon_as_template(true)
                .title("…")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => show_main(app),
                    "scan" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.emit("trigger-scan", ());
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        if let Some(w) = app.get_webview_window("main") {
                            let visible = w.is_visible().unwrap_or(false);
                            if visible {
                                let _ = w.hide();
                            } else {
                                let _ = w.show();
                                let _ = w.set_focus();
                            }
                        }
                    }
                })
                .build(app)?;

            // Tray updater: every 30 s read the guard's state file. Free GB, ` !` when low,
            // ` ×` when heavy jobs are refused, ` ?` when the file is over 10 minutes old or
            // missing (then the number comes from `df`). The app raises no alerts and
            // runs no clean on its own; the guard is the only background watcher.
            let tray_handle = tray.clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    // Bundled guard only: no launchd job writes the state, so measure when it is old.
                    let _ = tokio::task::spawn_blocking(|| guard::refresh_state_if_stale(guard::BUNDLED_STATE_MAX_AGE_S)).await;
                    let status = guard::read_status().ok();
                    let title = tokio::task::spawn_blocking(move || {
                        let fallback = disk::df_free_bytes().map(|b| b as f64 / 1_073_741_824.0).unwrap_or(0.0);
                        tray_title(status.as_ref(), fallback)
                    })
                    .await
                    .unwrap_or_else(|_| "…".to_string());
                    let _ = tray_handle.set_title(Some(title));
                    tokio::time::sleep(Duration::from_secs(30)).await;
                }
            });

            // Hide the dock icon on macOS, we live in the menubar.
            #[cfg(target_os = "macos")]
            {
                let _ = app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                // Don't quit, just hide the popover.
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building disk-doctor")
        .run(|_app, _event| {
            // Opening the app again while it runs (Spotlight, Finder, `open -a`) shows the
            // window. Before this only the menu bar item could open it.
            #[cfg(target_os = "macos")]
            {
                if let tauri::RunEvent::Reopen { .. } = _event {
                    show_main(_app);
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn tray_title_marks() {
        let ok = json!({"free_gb": 64.7, "low": false, "blockers": [], "age_s": 20});
        assert_eq!(tray_title(Some(&ok), 0.0), "65 GB");
        let low = json!({"free_gb": 18.2, "low": true, "blockers": ["swap 9 GB over 8"], "age_s": 20});
        assert_eq!(tray_title(Some(&low), 0.0), "18 GB ! \u{00d7}");
        let stale = json!({"free_gb": 40.0, "low": false, "blockers": [], "age_s": 700});
        assert_eq!(tray_title(Some(&stale), 0.0), "40 GB ?");
        assert_eq!(tray_title(None, 33.4), "33 GB ?");
    }
}
