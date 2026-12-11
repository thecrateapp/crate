/// Whether this install can replace itself. Only the AppImage can on Linux:
/// `.deb`, `.rpm` and the Arch package belong to the system package manager.
fn installs_in_place(is_linux: bool, appimage: Option<&str>) -> bool {
    !is_linux || appimage.is_some_and(|path| !path.is_empty())
}

#[tauri::command]
pub fn desktop_update_in_place() -> bool {
    installs_in_place(
        cfg!(target_os = "linux"),
        std::env::var("APPIMAGE").ok().as_deref(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn macos_and_windows_always_update_in_place() {
        assert!(installs_in_place(false, None));
        assert!(installs_in_place(false, Some("")));
    }

    #[test]
    fn an_appimage_updates_in_place() {
        assert!(installs_in_place(true, Some("/home/u/Crate.AppImage")));
    }

    #[test]
    fn a_packaged_linux_install_does_not() {
        assert!(!installs_in_place(true, None));
        assert!(!installs_in_place(true, Some("")));
    }
}
