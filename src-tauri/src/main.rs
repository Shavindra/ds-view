#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::DialogExt;

#[derive(Deserialize, Serialize)]
struct Project {
    name: String,
    title: String,
    url: String,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Ready {
    Project(Project),
    Error { error: String },
}

struct Viewer(Child, String);

impl Viewer {
    fn open(root: PathBuf) -> Result<(Self, Project), String> {
        let path = std::env::current_exe()
            .map_err(|e| e.to_string())?
            .with_file_name(format!("ds-reader{}", std::env::consts::EXE_SUFFIX));
        let mut command = Command::new(path);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            command.process_group(0);
        }
        let mut viewer = Self(
            command
                .arg("--view")
                .arg(root)
                .stdin(Stdio::piped())
                .stdout(Stdio::piped())
                .stderr(Stdio::inherit())
                .spawn()
                .map_err(|e| format!("Could not start the catalogue viewer: {e}"))?,
            String::new(),
        );
        let output = viewer.0.stdout.take().expect("piped stdout");
        let (tx, rx) = mpsc::sync_channel(1);
        std::thread::spawn(move || {
            let _ = tx.send(BufReader::new(output).lines().next());
        });
        let line = rx
            .recv_timeout(Duration::from_secs(60))
            .map_err(|_| "The viewer did not start within 60 seconds.")?
            .ok_or("The catalogue viewer stopped before opening the project.")?
            .map_err(|e| e.to_string())?;
        match serde_json::from_str(&line).map_err(|e| format!("Invalid viewer response: {e}"))? {
            Ready::Project(project) => {
                viewer.1 = project.url.clone();
                Ok((viewer, project))
            }
            Ready::Error { error } => Err(error),
        }
    }
}

impl Drop for Viewer {
    fn drop(&mut self) {
        // EOF asks the viewer to close its sockets and clean up its frozen runtime.
        drop(self.0.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(8);
        while Instant::now() < deadline {
            match self.0.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) => std::thread::sleep(Duration::from_millis(50)),
                Err(_) => break,
            }
        }
        // The one-file sidecar has a bootloader and a Python child.
        #[cfg(unix)]
        let _ = Command::new("/bin/kill")
            .args(["-KILL", "--", &format!("-{}", self.0.id())])
            .status();
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill.exe")
                .creation_flags(0x08000000)
                .args(["/T", "/F", "/PID", &self.0.id().to_string()])
                .status();
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[derive(Default)]
struct Sessions {
    active: Option<Viewer>,
    pending: Option<Viewer>,
    last_path: Option<PathBuf>,
}

#[derive(Default)]
struct CurrentViewer(Mutex<Sessions>);

#[derive(Default)]
struct InitialFolder(Mutex<Option<PathBuf>>);

#[tauri::command]
async fn open_project(
    app: AppHandle,
    initial: bool,
    retry: bool,
) -> Result<Option<Project>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<CurrentViewer>();
        let path = if retry {
            state
                .0
                .lock()
                .map_err(|_| "Viewer lock unavailable")?
                .last_path
                .clone()
        } else if initial {
            app.state::<InitialFolder>()
                .0
                .lock()
                .map_err(|_| "Folder lock unavailable")?
                .take()
        } else {
            app.dialog()
                .file()
                .set_title("Open project folder")
                .blocking_pick_folder()
                .map(|path| path.into_path().map_err(|e| e.to_string()))
                .transpose()?
        };
        let Some(root) = path else { return Ok(None) };
        state
            .0
            .lock()
            .map_err(|_| "Viewer lock unavailable")?
            .last_path = Some(root.clone());
        let (viewer, project) = Viewer::open(root)?;
        // Keep serving the current frame until the replacement renders successfully.
        let previous = state
            .0
            .lock()
            .map_err(|_| "Viewer lock unavailable")?
            .pending
            .replace(viewer);
        drop(previous);
        Ok(Some(project))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn finish_open(app: AppHandle, url: String, accept: bool) -> Result<(), String> {
    let previous = {
        let state = app.state::<CurrentViewer>();
        let mut sessions = state.0.lock().map_err(|_| "Viewer lock unavailable")?;
        let Some(candidate) = sessions.pending.as_mut().filter(|v| v.1 == url) else {
            return Err("The project selection has changed.".into());
        };
        if accept && candidate.0.try_wait().map_err(|e| e.to_string())?.is_some() {
            return Err("The viewer stopped before rendering.".into());
        }
        let candidate = sessions.pending.take();
        if accept {
            std::mem::replace(&mut sessions.active, candidate)
        } else {
            candidate
        }
    };
    tauri::async_runtime::spawn_blocking(move || drop(previous));
    Ok(())
}

#[tauri::command]
fn viewer_alive(app: AppHandle, url: String) -> Result<bool, String> {
    let state = app.state::<CurrentViewer>();
    let mut sessions = state.0.lock().map_err(|_| "Viewer lock unavailable")?;
    let Sessions {
        active, pending, ..
    } = &mut *sessions;
    for viewer in [active, pending].into_iter().flatten() {
        if viewer.1 == url {
            return viewer
                .0
                .try_wait()
                .map(|status| status.is_none())
                .map_err(|e| e.to_string());
        }
    }
    Ok(false)
}

#[tauri::command]
fn build_info() -> &'static str {
    include_str!("../../.reader-build/build-info.json")
}

fn main() {
    let initial = std::env::args_os()
        .nth(1)
        .map(PathBuf::from)
        .filter(|p| p.is_dir());
    let app = tauri::Builder::default()
        .manage(CurrentViewer::default())
        .manage(InitialFolder(Mutex::new(initial)))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            open_project,
            finish_open,
            viewer_alive,
            build_info
        ])
        .build(tauri::generate_context!())
        .expect("could not start DS View");
    app.run(|app, event| {
        if let tauri::RunEvent::Exit = event {
            if let Ok(mut viewer) = app.state::<CurrentViewer>().0.lock() {
                viewer.pending.take();
                viewer.active.take();
            }
        }
    });
}
