use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;
use tauri::{Emitter, Manager};

pub const QUIT_REQUESTED_EVENT: &str = "crate:quit-requested";

// Listen closes the open play and waits for its POST (2 s at most) before it
// calls `quit_app`; this is the ceiling if it never answers.
const EXIT_DEADLINE: Duration = Duration::from_millis(2500);

static EXIT_REQUESTED: AtomicBool = AtomicBool::new(false);

fn claim(flag: &AtomicBool) -> bool {
    !flag.swap(true, Ordering::SeqCst)
}

fn begin<R: tauri::Runtime>(app: &tauri::AppHandle<R>) {
    let notified = app
        .get_webview_window("main")
        .is_some_and(|window| window.emit(QUIT_REQUESTED_EVENT, ()).is_ok());
    if !notified {
        app.exit(0);
        return;
    }
    let app = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(EXIT_DEADLINE);
        app.exit(0);
    });
}

/// Quit from the menu, the tray or MPRIS. A second request while the first is
/// still flushing quits at once.
pub fn request_exit<R: tauri::Runtime>(app: &tauri::AppHandle<R>) {
    if !claim(&EXIT_REQUESTED) {
        app.exit(0);
        return;
    }
    begin(app);
}

/// `RunEvent::ExitRequested`. Only an exit the system asked for (`code` is
/// `None`: Cmd+Q from the Dock, log out, shutdown) can be held back; one
/// started through `AppHandle::exit` cannot, and is ours already.
pub fn on_exit_requested<R: tauri::Runtime>(
    app: &tauri::AppHandle<R>,
    code: Option<i32>,
    api: &tauri::ExitRequestApi,
) {
    if code.is_some() || !claim(&EXIT_REQUESTED) {
        return;
    }
    api.prevent_exit();
    begin(app);
}

#[tauri::command]
pub fn quit_app(app: tauri::AppHandle) {
    app.exit(0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_first_exit_request_is_claimed() {
        let flag = AtomicBool::new(false);
        assert!(claim(&flag));
        assert!(!claim(&flag));
        assert!(!claim(&flag));
    }

    #[test]
    fn the_flush_ceiling_leaves_room_for_the_listen_timeout() {
        assert!(EXIT_DEADLINE > Duration::from_millis(2000));
    }

    #[test]
    fn the_event_name_matches_the_listen_bridge() {
        assert_eq!(QUIT_REQUESTED_EVENT, "crate:quit-requested");
    }
}
