use std::process::Stdio;

use tauri::ipc::Channel;
use tokio::io::AsyncBufReadExt;
use tokio::process::Command;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn cli_path() -> String {
    std::env::var("HSGF_CLI").unwrap_or_else(|_| "hsgf".to_string())
}

#[tauri::command]
async fn run_hsgf(args: Vec<String>, on_event: Channel<String>) -> Result<String, String> {
    let cli = cli_path();
    let mut command = Command::new(&cli);
    command
        .args(&args)
        // Otherwise Python on Windows writes paths in the system's code page, not UTF-8.
        .env("PYTHONUTF8", "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // Without this, Windows opens a console window for the CLI.
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command
        .spawn()
        .map_err(|e| format!("could not start {cli}: {e}"))?;

    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "no stdout handle".to_string())?;
    let mut stderr = child
        .stderr
        .take()
        .ok_or_else(|| "no stderr handle".to_string())?;

    let stdout_task = tokio::spawn(async move {
        let mut lines = String::new();
        let mut reader = tokio::io::BufReader::new(stdout).lines();
        while let Ok(Some(line)) = reader.next_line().await {
            let _ = on_event.send(line.clone());
            lines.push_str(&line);
            lines.push('\n');
        }
        lines
    });

    let stderr_task = tokio::spawn(async move {
        let mut buf = Vec::new();
        let _ = tokio::io::copy(&mut stderr, &mut buf).await;
        String::from_utf8_lossy(&buf).into_owned()
    });

    let status = child
        .wait()
        .await
        .map_err(|e| format!("wait failed: {e}"))?;
    let _stdout = stdout_task.await;
    let stderr_text = stderr_task.await.unwrap_or_default();

    if status.success() {
        Ok("ok".into())
    } else {
        let code = status.code().unwrap_or(-1);
        Err(format!(
            "hsgf exited with code {code}: {}",
            stderr_text.trim()
        ))
    }
}

#[tauri::command]
fn list_packages(folder: String) -> Result<Vec<String>, String> {
    let dir = std::path::Path::new(&folder);
    if !dir.is_dir() {
        return Err(format!("not a directory: {folder}"));
    }
    let entries = std::fs::read_dir(dir)
        .map_err(|e| format!("cannot read {folder}: {e}"))?;
    let mut packages = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|e| format!("cannot read {folder}: {e}"))?;
        let path = entry.path();
        if path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("hsgf")) {
            packages.push(path.to_string_lossy().into_owned());
        }
    }
    packages.sort();
    Ok(packages)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![run_hsgf, list_packages])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
