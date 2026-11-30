use std::fs::OpenOptions;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri_plugin_dialog::DialogExt;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Emitter, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

// No macOS a primeira abertura inclui a verificação do Gatekeeper em centenas de binários.
const BACKEND_READY_TIMEOUT: Duration =
    Duration::from_secs(if cfg!(target_os = "macos") { 180 } else { 45 });
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
#[cfg(not(target_os = "macos"))]
const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
#[cfg(not(target_os = "macos"))]
const RUN_VALUE: &str = "DroidNote";
const AUTOSTART_ARG: &str = "--autostart";
/// Cápsula parada (32 px) mais o padding de 8 px da caixa medida pela mini.
const BUBBLE_WINDOW: f64 = 48.0;
const BUBBLE_MARGIN: f64 = 24.0;

#[derive(Clone, Serialize)]
pub struct BackendInfo {
    pub url: String,
    pub token: String,
}

pub struct AppState {
    pub backend: Mutex<Option<BackendInfo>>,
    pub backend_pid: Mutex<Option<u32>>,
    /// Último estado publicado da janela principal; evita repetir o evento a cada Resized.
    pub main_state: Mutex<&'static str>,
}

#[tauri::command]
fn get_backend(state: tauri::State<AppState>) -> Result<BackendInfo, String> {
    state
        .backend
        .lock()
        .map_err(|err| err.to_string())?
        .clone()
        .ok_or_else(|| "Backend ainda não está pronto".into())
}

#[derive(Clone, Deserialize)]
pub struct SaveFilter {
    pub name: String,
    pub extensions: Vec<String>,
}

/// Exportação: o diálogo "Salvar" roda aqui no Rust e só o caminho que o usuário
/// escolheu é gravado. A interface nunca manda um caminho, então nada no webview
/// consegue escrever em outro lugar do disco. Devolve o caminho gravado, ou None
/// quando a pessoa cancelou.
#[tauri::command]
async fn save_export_file(
    app: tauri::AppHandle,
    name: String,
    filters: Vec<SaveFilter>,
    bytes: Vec<u8>,
) -> Result<Option<String>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut builder = app.dialog().file().set_file_name(&name);
        for filter in &filters {
            let extensions: Vec<&str> = filter.extensions.iter().map(String::as_str).collect();
            builder = builder.add_filter(&filter.name, &extensions);
        }
        let Some(chosen) = builder.blocking_save_file() else {
            return Ok(None);
        };
        let path = chosen.into_path().map_err(|err| err.to_string())?;
        std::fs::write(&path, bytes).map_err(|err| err.to_string())?;
        Ok(Some(path.to_string_lossy().to_string()))
    })
    .await
    .map_err(|err| err.to_string())?
}

#[cfg(not(target_os = "macos"))]
/// Valor gravado em HKCU\...\Run: exe entre aspas + --autostart.
fn run_value(exe: &std::path::Path) -> String {
    format!("\"{}\" {AUTOSTART_ARG}", exe.display())
}

#[cfg(not(target_os = "macos"))]
fn reg(args: &[&str]) -> std::io::Result<std::process::ExitStatus> {
    // Caminho absoluto: um reg.exe plantado na pasta do app não é usado.
    let root = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
    let mut command = Command::new(PathBuf::from(root).join("System32").join("reg.exe"));
    command.args(args).stdout(Stdio::null()).stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command.status()
}

#[cfg(not(target_os = "macos"))]
fn autostart_registered() -> bool {
    reg(&["query", RUN_KEY, "/v", RUN_VALUE])
        .map(|status| status.success())
        .unwrap_or(false)
}

/// None = não suportado (build de debug: nunca registrar target/debug no Run).
#[tauri::command]
fn autostart_get() -> Option<bool> {
    if cfg!(debug_assertions) {
        return None;
    }
    Some(autostart_registered())
}

#[tauri::command]
fn autostart_set(enabled: bool) -> Result<bool, String> {
    if cfg!(debug_assertions) {
        return Err("unsupported".into());
    }
    write_autostart(enabled)?;
    let now = autostart_registered();
    if now == enabled {
        Ok(now)
    } else {
        Err(if cfg!(target_os = "macos") {
            "Não foi possível alterar a abertura ao iniciar a sessão".into()
        } else {
            "Não foi possível alterar a inicialização com o Windows".into()
        })
    }
}

#[cfg(not(target_os = "macos"))]
fn write_autostart(enabled: bool) -> Result<(), String> {
    if enabled {
        let exe = std::env::current_exe().map_err(|err| err.to_string())?;
        let value = run_value(&exe);
        reg(&["add", RUN_KEY, "/v", RUN_VALUE, "/t", "REG_SZ", "/d", &value, "/f"])
            .map_err(|err| err.to_string())?;
    } else {
        // Apagar valor inexistente falha no reg.exe; o query em autostart_set decide.
        let _ = reg(&["delete", RUN_KEY, "/v", RUN_VALUE, "/f"]);
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn launch_agent_path() -> Option<PathBuf> {
    std::env::var_os("HOME").map(|home| {
        PathBuf::from(home).join("Library/LaunchAgents/com.droidwerk.droidnote.plist")
    })
}

#[cfg(target_os = "macos")]
fn launch_agent_plist(exe: &std::path::Path) -> String {
    let exe = exe
        .display()
        .to_string()
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;");
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.droidwerk.droidnote</string>
  <key>ProgramArguments</key><array><string>{exe}</string><string>{AUTOSTART_ARG}</string></array>
  <key>AssociatedBundleIdentifiers</key><string>com.droidwerk.droidnote</string>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
"#
    )
}

#[cfg(target_os = "macos")]
fn autostart_registered() -> bool {
    launch_agent_path().is_some_and(|path| path.exists())
}

/// LaunchAgent do usuário: o launchd lê no próximo login, sem precisar de launchctl.
#[cfg(target_os = "macos")]
fn write_autostart(enabled: bool) -> Result<(), String> {
    let path = launch_agent_path().ok_or("HOME não definido")?;
    if !enabled {
        let _ = std::fs::remove_file(path);
        return Ok(());
    }
    let exe = std::env::current_exe().map_err(|err| err.to_string())?;
    // Aberto do DMG ou em quarentena, o caminho some no próximo login.
    if exe.starts_with("/Volumes") || exe.to_string_lossy().contains("/AppTranslocation/") {
        return Err("Mova o DroidNote para a pasta Aplicativos e tente de novo".into());
    }
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|err| err.to_string())?;
    }
    std::fs::write(path, launch_agent_plist(&exe)).map_err(|err| err.to_string())
}

fn external_backend() -> Option<BackendInfo> {
    match std::env::var("DROIDNOTE_EXTERNAL_BACKEND") {
        Ok(value) if value == "1" => Some(BackendInfo {
            url: std::env::var("DROIDNOTE_URL")
                .unwrap_or_else(|_| "http://127.0.0.1:8765".to_string()),
            token: std::env::var("DROIDNOTE_TOKEN")
                .unwrap_or_else(|_| "dev-token".to_string()),
        }),
        _ => None,
    }
}

fn data_folder() -> PathBuf {
    let folder = if cfg!(debug_assertions) {
        "DroidNote-dev"
    } else {
        "DroidNote"
    };
    // Mesma base do backend (core/config.py).
    #[cfg(target_os = "macos")]
    let base = std::env::var_os("HOME")
        .map(|home| PathBuf::from(home).join("Library/Application Support"));
    #[cfg(not(target_os = "macos"))]
    let base = std::env::var_os("APPDATA").map(PathBuf::from);
    base.unwrap_or_else(|| PathBuf::from(".")).join(folder)
}

fn boot_error(msg: &str) {
    let dir = data_folder();
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::fs::write(dir.join("boot-error.log"), msg);
    append_backend_log(&format!("BOOT_ERROR {msg}"));
}

fn append_backend_log(line: &str) {
    let path = data_folder().join("logs").join("backend.log");
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(file, "{line}");
    }
}

fn sidecar_candidates(resource_dir: Option<PathBuf>, exe_dir: Option<PathBuf>) -> Vec<PathBuf> {
    let mut roots = Vec::new();
    if let Some(dir) = resource_dir {
        roots.push(dir.clone());
        roots.push(dir.join("resources"));
    }
    if let Some(dir) = exe_dir {
        roots.push(dir.clone());
        roots.push(dir.join("resources"));
    }
    let mut paths = Vec::new();
    for root in roots {
        paths.push(root.join("droidnote-backend").join(sidecar_file()));
    }
    paths
}

/// Executável do motor, relativo à pasta droidnote-backend. No macOS não há PyInstaller:
/// vai um Python por arquitetura, e cada fatia do binário universal escolhe o seu.
fn sidecar_file() -> PathBuf {
    if cfg!(target_os = "macos") {
        PathBuf::from(std::env::consts::ARCH).join("python/bin/python3.12")
    } else {
        PathBuf::from("droidnote-backend.exe")
    }
}

fn kill_backend(pid: Option<u32>) {
    let Some(pid) = pid else {
        return;
    };
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = Command::new("taskkill")
            .args(["/F", "/PID", &pid.to_string(), "/T"])
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    // O motor lidera o próprio grupo (spawn_backend): o sinal leva junto os filhos dele.
    #[cfg(unix)]
    {
        let _ = Command::new("/bin/kill")
            .args(["-TERM", "--", &format!("-{pid}")])
            .status();
    }
}

/// Se o app travar ou for morto à força, nenhum código dele roda: este vigia encerra o
/// grupo do motor (TERM e, 10 s depois, KILL) quando o processo do app some.
#[cfg(unix)]
fn watch_orphan(app_pid: u32, group: u32) -> std::io::Result<std::process::Child> {
    use std::os::unix::process::CommandExt;
    Command::new("/bin/sh")
        .args([
            "-c",
            r#"while kill -0 "$1" 2>/dev/null; do sleep 2; done
kill -TERM "-$2" 2>/dev/null || exit 0
sleep 10
kill -KILL "-$2" 2>/dev/null"#,
            "sh",
            &app_pid.to_string(),
            &group.to_string(),
        ])
        .process_group(0)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
}

fn parse_ready_line(line: &str) -> Option<BackendInfo> {
    let rest = line.strip_prefix("DROIDNOTE_READY ")?;
    let value: serde_json::Value = serde_json::from_str(rest).ok()?;
    let port = value.get("port").and_then(|item| item.as_u64()).unwrap_or(8765);
    let token = value
        .get("token")
        .and_then(|item| item.as_str())
        .unwrap_or("")
        .to_string();
    let host = value
        .get("host")
        .and_then(|item| item.as_str())
        .unwrap_or("127.0.0.1");
    Some(BackendInfo {
        url: format!("http://{host}:{port}"),
        token,
    })
}

fn spawn_backend(resource_dir: Option<PathBuf>) -> Result<(BackendInfo, u32), String> {
    let mut command = backend_command(resource_dir)?;
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    command.stdout(Stdio::piped());
    command.stderr(Stdio::piped());
    let mut child = command.spawn().map_err(|err| {
        let msg = if cfg!(target_os = "macos") {
            format!("Não foi possível iniciar o motor local ({err}). Se o macOS bloqueou o DroidNote, libere em Ajustes do Sistema > Privacidade e Segurança e tente de novo.")
        } else {
            format!("Não foi possível iniciar o motor local ({err}). Se o Windows Defender bloqueou o DroidNote, permita o aplicativo e tente de novo.")
        };
        boot_error(&msg);
        msg
    })?;
    let pid = child.id();
    #[cfg(unix)]
    match watch_orphan(std::process::id(), pid) {
        Ok(mut watcher) => {
            thread::spawn(move || {
                let _ = watcher.wait();
            });
        }
        Err(err) => append_backend_log(&format!("Vigia do motor não iniciou: {err}")),
    }
    if let Some(stderr) = child.stderr.take() {
        thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                append_backend_log(&line);
            }
        });
    }
    let stdout = child.stdout.take().ok_or_else(|| {
        let msg = "Backend sem stdout".to_string();
        boot_error(&msg);
        msg
    })?;
    let (tx, rx) = mpsc::channel::<Result<BackendInfo, String>>();
    thread::spawn(move || {
        let mut lines = BufReader::new(stdout).lines();
        while let Some(line) = lines.next() {
            let line = match line {
                Ok(line) => line,
                Err(err) => {
                    let _ = tx.send(Err(err.to_string()));
                    return;
                }
            };
            if line.starts_with("DROIDNOTE_READY ") {
                append_backend_log("DROIDNOTE_READY [redacted]");
                match parse_ready_line(&line) {
                    Some(info) => {
                        let _ = tx.send(Ok(info));
                    }
                    None => {
                        let _ = tx.send(Err("DROIDNOTE_READY inválido".into()));
                    }
                }
                for extra in lines.map_while(Result::ok) {
                    append_backend_log(&extra);
                }
                return;
            }
            append_backend_log(&line);
        }
        let _ = tx.send(Err("Backend não publicou DROIDNOTE_READY".into()));
    });
    match rx.recv_timeout(BACKEND_READY_TIMEOUT) {
        Ok(Ok(info)) => {
            thread::spawn(move || {
                let _ = child.wait();
            });
            Ok((info, pid))
        }
        Ok(Err(msg)) => {
            kill_backend(Some(pid));
            let _ = child.kill();
            let friendly = if cfg!(target_os = "macos") {
                format!("{msg}. Reinstale o DroidNote e tente de novo.")
            } else {
                format!("{msg}. Se o antivírus quarentenou um arquivo, restaure o DroidNote e tente de novo.")
            };
            boot_error(&friendly);
            Err(friendly)
        }
        Err(_) => {
            kill_backend(Some(pid));
            let _ = child.kill();
            let msg = if cfg!(target_os = "macos") {
                "O DroidNote demorou demais para iniciar. Feche o app e abra de novo; se o macOS bloqueou um componente, libere em Ajustes do Sistema > Privacidade e Segurança."
            } else {
                "O DroidNote demorou demais para iniciar. Se o Windows bloqueou um componente, permita o DroidNote e o droidnote-backend no Defender e tente de novo."
            };
            boot_error(msg);
            Err(msg.into())
        }
    }
}

fn backend_command(resource_dir: Option<PathBuf>) -> Result<Command, String> {
    if cfg!(debug_assertions) {
        let backend_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../backend");
        // No macOS não existe "python" no sistema: usa o .venv do uv.
        let venv = backend_dir.join(".venv/bin/python");
        let python = if cfg!(windows) {
            PathBuf::from("python")
        } else if venv.exists() {
            venv
        } else {
            PathBuf::from("python3")
        };
        let mut command = Command::new(python);
        command.args(["-m", "app"]);
        command.current_dir(&backend_dir);
        command.env("PYTHONPATH", &backend_dir);
        command.env("DROIDNOTE_DATA_DIR", data_folder());
        return Ok(command);
    }
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(PathBuf::from));
    let tried = sidecar_candidates(resource_dir, exe_dir.clone());
    let sidecar = tried.iter().find(|path| path.exists()).cloned();
    let Some(sidecar) = sidecar else {
        let msg = format!(
            "O motor local não foi encontrado. Reinstale o DroidNote. Caminhos tentados: {}",
            tried
                .iter()
                .map(|path| path.display().to_string())
                .collect::<Vec<_>>()
                .join(" | ")
        );
        boot_error(&msg);
        return Err(msg);
    };
    let mut command = Command::new(&sidecar);
    // pasta droidnote-backend = caminho do executável menos a parte relativa.
    if let Some(dir) = sidecar.ancestors().nth(sidecar_file().components().count()) {
        command.current_dir(dir);
        if cfg!(target_os = "macos") {
            // -I ignora variáveis e cwd do usuário; -B não grava .pyc e não quebra a assinatura.
            command.args(["-I", "-B", "-m", "app"]);
            command.env("DROIDNOTE_PACKAGED", "1");
            command.env("DROIDNOTE_NATIVE_DIR", dir);
        }
    }
    Ok(command)
}

fn focus_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
    set_main_state(app, "shown");
}

/// Publica "main-window-state" e mostra/esconde a bolha aqui no Rust: o webview
/// principal minimizado ou oculto tem JS estrangulado e reagiria tarde.
fn set_main_state(app: &tauri::AppHandle, state: &'static str) {
    let away = matches!(state, "minimized" | "hidden");
    let bubble = app.get_webview_window("mini");
    // Antes do dedup: um segundo "minimized" ainda resgata uma bolha perdida.
    if let (true, Some(bubble)) = (away, &bubble) {
        raise_bubble(bubble);
    }
    if let Ok(mut last) = app.state::<AppState>().main_state.lock() {
        if *last == state {
            return;
        }
        *last = state;
    }
    if let (false, Some(bubble)) = (away, &bubble) {
        let _ = bubble.hide();
    }
    let _ = app.emit("main-window-state", serde_json::json!({ "state": state }));
}

/// Traz a bolha de volta: desminimiza, mostra e reafirma o topmost. O tao só aplica
/// always_on_top quando o valor muda, então false -> true força o SetWindowPos.
fn raise_bubble(bubble: &tauri::WebviewWindow) {
    let _ = bubble.unminimize();
    let _ = bubble.show();
    // No macOS, set_always_on_top rebaixaria o nível do painel.
    #[cfg(target_os = "macos")]
    float_bubble(bubble);
    #[cfg(not(target_os = "macos"))]
    {
        let _ = bubble.set_always_on_top(false);
        let _ = bubble.set_always_on_top(true);
    }
}

/// Só um NSPanel não ativável aparece sobre o app em tela cheia de outro (Zoom, Meet,
/// Teams), e o tao só cria NSWindow: troca a classe da janela por esta. O ivar
/// "focusable" repete o do TaoWindow, que o tao lê e grava pelo nome.
#[cfg(target_os = "macos")]
fn bubble_panel_class() -> &'static objc2::runtime::AnyClass {
    use objc2::runtime::{AnyClass, AnyObject, Bool, ClassBuilder, Sel};

    extern "C-unwind" fn focusable(this: &AnyObject, _: Sel) -> Bool {
        this.class()
            .instance_variable(c"focusable")
            // SAFETY: o ivar é declarado como Bool logo abaixo.
            .map_or(Bool::NO, |ivar| unsafe { *ivar.load::<Bool>(this) })
    }

    static CLASS: std::sync::OnceLock<&'static AnyClass> = std::sync::OnceLock::new();
    CLASS.get_or_init(|| {
        let mut builder = ClassBuilder::new(c"DroidNoteBubblePanel", objc2::class!(NSPanel))
            .expect("classe da bolha já registrada");
        builder.add_ivar::<Bool>(c"focusable");
        // SAFETY: assinatura de canBecomeKeyWindow/canBecomeMainWindow: () -> BOOL.
        unsafe {
            let method = focusable as extern "C-unwind" fn(_, _) -> _;
            builder.add_method(objc2::sel!(canBecomeKeyWindow), method);
            builder.add_method(objc2::sel!(canBecomeMainWindow), method);
        }
        builder.register()
    })
}

/// Sobre tudo, em todas as Mesas e junto de apps em tela cheia, sem ativar o DroidNote.
#[cfg(target_os = "macos")]
fn float_bubble(bubble: &tauri::WebviewWindow) {
    let window = bubble.clone();
    let _ = bubble.run_on_main_thread(move || {
        use objc2::msg_send;
        use objc2::runtime::{AnyObject, Bool};
        let Ok(pointer) = window.ns_window() else {
            return;
        };
        // SAFETY: NSWindow viva da própria bolha, usada na thread principal.
        let Some(ns_window) = (unsafe { pointer.cast::<AnyObject>().as_ref() }) else {
            return;
        };
        let panel = bubble_panel_class();
        // A troca só é segura se a classe nova couber no objeto já alocado.
        if ns_window.class() != panel && panel.instance_size() <= ns_window.class().instance_size() {
            // SAFETY: mesmo tamanho e mesmo ivar; NSPanel é subclasse de NSWindow.
            unsafe { AnyObject::set_class(ns_window, panel) };
        }
        const NONACTIVATING_PANEL: usize = 1 << 7;
        const CAN_JOIN_ALL_SPACES: usize = 1 << 0;
        const FULL_SCREEN_AUXILIARY: usize = 1 << 8;
        const STATUS_WINDOW_LEVEL: isize = 25;
        // SAFETY: seletores públicos de NSWindow com os tipos do AppKit.
        unsafe {
            let mask: usize = msg_send![ns_window, styleMask];
            let _: () = msg_send![ns_window, setStyleMask: mask | NONACTIVATING_PANEL];
            let _: () = msg_send![ns_window, setHidesOnDeactivate: Bool::NO];
            let _: () = msg_send![ns_window, setCollectionBehavior: CAN_JOIN_ALL_SPACES | FULL_SCREEN_AUXILIARY];
            let _: () = msg_send![ns_window, setLevel: STATUS_WINDOW_LEVEL];
            let visible: Bool = msg_send![ns_window, isVisible];
            if visible.as_bool() {
                let _: () = msg_send![ns_window, orderFrontRegardless];
            }
        }
    });
}

/// Pergunta pendente (silêncio, música, fim do evento): a bolha aparece mesmo com a principal aberta.
#[tauri::command]
fn surface_mini(app: tauri::AppHandle) {
    if let Some(bubble) = app.get_webview_window("mini") {
        raise_bubble(&bubble);
    }
}

fn on_main_window_event(window: &tauri::Window, event: &WindowEvent) {
    let app = window.app_handle();
    match event {
        WindowEvent::CloseRequested { api, .. } => {
            api.prevent_close();
            let _ = window.hide();
            set_main_state(app, "hidden");
        }
        // Windows não tem evento de minimizar: minimizar gera Resized 0x0.
        WindowEvent::Resized(_) => {
            if window.is_minimized().unwrap_or(false) {
                set_main_state(app, "minimized");
            } else if window.is_visible().unwrap_or(false) {
                set_main_state(app, "restored");
            }
        }
        // Foco chega também com a janela minimizada (clique na barra): não esconde a bolha nesse caso.
        WindowEvent::Focused(true)
            if !window.is_minimized().unwrap_or(false) && window.is_visible().unwrap_or(false) =>
        {
            set_main_state(app, "restored")
        }
        _ => {}
    }
}

/// Bolha criada oculta no início, para o WS dela já estar conectado quando aparecer.
fn create_bubble(app: &tauri::App) -> tauri::Result<()> {
    let builder =
        WebviewWindowBuilder::new(app, "mini", WebviewUrl::App("index.html#mini".into()))
            .title("DroidNote")
            .inner_size(BUBBLE_WINDOW, BUBBLE_WINDOW)
            .visible(false)
            // No macOS o nível vem de float_bubble.
            .always_on_top(!cfg!(target_os = "macos"))
            .decorations(false)
            .skip_taskbar(true)
            .transparent(true)
            .shadow(false)
            .focusable(false)
            // Sem botão de minimizar: Win+Down/Win+M com a bolha focada sumiam com ela (sem barra de tarefas).
            .minimizable(false)
            .resizable(false);
    // Clicável de primeira mesmo com outro app em foco.
    #[cfg(target_os = "macos")]
    let builder = builder.accept_first_mouse(true);
    let bubble = builder.build()?;
    #[cfg(target_os = "macos")]
    float_bubble(&bubble);
    // Em px físicos e pela borda externa: posição lógica converte pela escala do monitor
    // onde a janela nasceu, e a moldura invisível do Windows deixa a borda externa maior que 48.
    if let Some(monitor) = app.primary_monitor()? {
        let area = monitor.work_area();
        let outer = bubble.outer_size()?;
        let margin = (BUBBLE_MARGIN * monitor.scale_factor()).round() as i32;
        bubble.set_position(tauri::PhysicalPosition::new(
            area.position.x + area.size.width as i32 - outer.width as i32 - margin,
            area.position.y + area.size.height as i32 - outer.height as i32 - margin,
        ))?;
    }
    Ok(())
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            if !argv.iter().any(|arg| arg == AUTOSTART_ARG) {
                focus_main_window(app);
            }
        }))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(AppState {
            backend: Mutex::new(None),
            backend_pid: Mutex::new(None),
            main_state: Mutex::new(""),
        })
        .invoke_handler(tauri::generate_handler![
            get_backend,
            save_export_file,
            autostart_get,
            autostart_set,
            surface_mini
        ])
        .on_window_event(|window, event| {
            if window.label() == "main" {
                on_main_window_event(window, event);
            }
        })
        .setup(|app| {
            let resource_dir = app.path().resource_dir().ok();
            let info = match external_backend() {
                Some(info) => info,
                None => {
                    let (info, pid) = spawn_backend(resource_dir).map_err(|err| {
                        boot_error(&err);
                        err
                    })?;
                    if let Ok(mut slot) = app.state::<AppState>().backend_pid.lock() {
                        *slot = Some(pid);
                    }
                    info
                }
            };
            if let Ok(mut slot) = app.state::<AppState>().backend.lock() {
                *slot = Some(info.clone());
            }
            let quit = MenuItem::with_id(app, "quit", "Sair", true, None::<&str>)?;
            let show = MenuItem::with_id(app, "show", "Abrir DroidNote", true, None::<&str>)?;
            let toggle =
                MenuItem::with_id(app, "toggle", "Ligar/Desligar captura", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &toggle, &quit])?;
            let _tray = TrayIconBuilder::with_id("main")
                .menu(&menu)
                .tooltip("DroidNote")
                .icon(app.default_window_icon().cloned().expect("icon"))
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "quit" => {
                        let pid = app
                            .state::<AppState>()
                            .backend_pid
                            .lock()
                            .ok()
                            .and_then(|guard| *guard);
                        kill_backend(pid);
                        app.exit(0);
                    }
                    "show" => focus_main_window(app),
                    "toggle" => {
                        let _ = app.emit("tray-toggle-capture", ());
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    // Na barra de menus do Mac o clique abre o menu; focar a janela o fecharia.
                    if cfg!(target_os = "macos") {
                        return;
                    }
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        focus_main_window(tray.app_handle());
                    }
                })
                .build(app)?;
            create_bubble(app)?;
            // Outra janela topmost (Teams, Meet, Zoom) cobre a bolha não ativável; reafirma a cada 4 s.
            // ponytail: polling; trocar por SetWinEventHook(EVENT_SYSTEM_FOREGROUND) se a CPU pesar.
            // No macOS o nível flutuante se mantém sozinho.
            #[cfg(not(target_os = "macos"))]
            let handle = app.handle().clone();
            #[cfg(not(target_os = "macos"))]
            thread::spawn(move || loop {
                thread::sleep(Duration::from_secs(4));
                if let Some(bubble) = handle.get_webview_window("mini") {
                    if bubble.is_visible().unwrap_or(false) {
                        let _ = bubble.set_always_on_top(false);
                        let _ = bubble.set_always_on_top(true);
                    }
                }
            });
            // O macOS não gera evento ao minimizar (nem Resized): consulta a janela.
            #[cfg(target_os = "macos")]
            {
                let handle = app.handle().clone();
                thread::spawn(move || loop {
                    thread::sleep(Duration::from_millis(500));
                    let Some(main) = handle.get_webview_window("main") else {
                        continue;
                    };
                    let was = handle
                        .state::<AppState>()
                        .main_state
                        .lock()
                        .is_ok_and(|state| *state == "minimized");
                    let minimized = main.is_minimized().unwrap_or(false);
                    if minimized && !was {
                        set_main_state(&handle, "minimized");
                    } else if !minimized && was && main.is_visible().unwrap_or(false) {
                        set_main_state(&handle, "restored");
                    }
                });
            }
            // A janela nasce oculta (tauri.conf.json) e aparece aqui, já pronta, sem flash.
            // Também no --autostart: iniciar com o Windows abre o app, não só a bandeja.
            focus_main_window(app.handle());
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("erro ao iniciar DroidNote")
        .run(|app, event| {
            // Clique no ícone do Dock com a janela fechada ou minimizada.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { .. } = event {
                focus_main_window(app);
            }
            if let tauri::RunEvent::Exit = event {
                let pid = app
                    .state::<AppState>()
                    .backend_pid
                    .lock()
                    .ok()
                    .and_then(|guard| *guard);
                kill_backend(pid);
            }
        });
}

#[cfg(test)]
mod tests {
    use super::{parse_ready_line, sidecar_candidates};

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn run_value_quotes_exe_and_adds_flag() {
        let exe = PathBuf::from(r"C:\Program Files\DroidNote\DroidNote.exe");
        assert_eq!(
            super::run_value(&exe),
            r#""C:\Program Files\DroidNote\DroidNote.exe" --autostart"#
        );
    }
    use std::path::PathBuf;

    #[cfg(target_os = "macos")]
    #[test]
    fn app_bundle_sidecar_follows_running_arch() {
        let resources = PathBuf::from("/Applications/DroidNote.app/Contents/Resources");
        let paths = sidecar_candidates(Some(resources.clone()), None);
        assert_eq!(
            paths[0],
            resources
                .join("droidnote-backend")
                .join(std::env::consts::ARCH)
                .join("python/bin/python3.12")
        );
        assert_eq!(
            paths[0].ancestors().nth(super::sidecar_file().components().count()),
            Some(resources.join("droidnote-backend").as_path())
        );
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn launch_agent_escapes_path_and_adds_flag() {
        let plist = super::launch_agent_plist(std::path::Path::new("/A & B/droidnote"));
        assert!(plist.contains("<string>/A &amp; B/droidnote</string><string>--autostart</string>"));
    }

    #[cfg(unix)]
    #[test]
    fn orphan_watcher_kills_group_when_owner_is_gone() {
        use std::os::unix::process::CommandExt;
        let mut owner = std::process::Command::new("/bin/sleep").arg("30").spawn().unwrap();
        let mut engine = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        let mut watcher = super::watch_orphan(owner.id(), engine.id()).unwrap();
        owner.kill().unwrap();
        owner.wait().unwrap();
        assert!(!engine.wait().unwrap().success());
        let _ = watcher.kill();
        let _ = watcher.wait();
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn bubble_panel_fits_in_a_tao_window() {
        // TaoWindow = NSWindow + um ivar Bool (alinhado em 8).
        let window = objc2::class!(NSWindow).instance_size();
        assert!(super::bubble_panel_class().instance_size() <= window + std::mem::size_of::<usize>());
    }

    #[cfg(unix)]
    #[test]
    fn kill_backend_signals_the_whole_group() {
        use std::os::unix::process::CommandExt;
        let mut engine = std::process::Command::new("/bin/sleep")
            .arg("30")
            .process_group(0)
            .spawn()
            .unwrap();
        super::kill_backend(Some(engine.id()));
        assert!(!engine.wait().unwrap().success());
    }

    #[cfg(windows)]
    #[test]
    fn nsis_layout_includes_resources_sidecar() {
        let install = PathBuf::from(r"C:\Users\tester\AppData\Local\DroidNote");
        let paths = sidecar_candidates(Some(install.clone()), Some(install));
        assert!(
            paths.iter().any(|path| path.ends_with(
                PathBuf::from("resources")
                    .join("droidnote-backend")
                    .join("droidnote-backend.exe")
            )),
            "missing NSIS sidecar path in {paths:?}"
        );
    }

    #[test]
    fn parse_ready_line_reads_port_and_token() {
        let info = parse_ready_line(
            r#"DROIDNOTE_READY {"host":"127.0.0.1","port":1234,"token":"abc"}"#,
        )
        .expect("ready line");
        assert_eq!(info.url, "http://127.0.0.1:1234");
        assert_eq!(info.token, "abc");
    }

    #[test]
    fn parse_ready_line_ignores_noise() {
        assert!(parse_ready_line("hello").is_none());
    }
}
