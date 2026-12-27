#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{Manager, RunEvent, State};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

struct InitialUiState {
    should_show_onboard: bool,
    has_license_key: bool,
    initial_font_size: u32,
    initial_theme: String,
    initial_ui_language: String,
}

struct SidecarState {
    port: u16,
    token: String,
    should_show_onboard: bool,
    has_license_key: bool,
    initial_font_size: u32,
    initial_theme: String,
    initial_ui_language: String,
    child: Mutex<Option<Child>>,
    instance_guard: Mutex<Option<single_instance::InstanceGuard>>,
}

#[derive(Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
    should_show_onboard: bool,
    has_license_key: bool,
    initial_font_size: u32,
    initial_theme: String,
    initial_ui_language: String,
}

fn read_initial_ui_state(data_dir: &PathBuf) -> InitialUiState {
    let default_state = InitialUiState {
        should_show_onboard: true,
        has_license_key: false,
        initial_font_size: 15,
        initial_theme: "system".to_string(),
        initial_ui_language: String::new(),
    };
    let cfg_path = data_dir.join("config.json");
    let raw = match std::fs::read_to_string(&cfg_path) {
        Ok(s) => s,
        Err(_) => return default_state,
    };
    let val: serde_json::Value = match serde_json::from_str(&raw) {
        Ok(v) => v,
        Err(_) => return default_state,
    };
    let act = val.get("activation");
    let key = act
        .and_then(|a| a.get("license_key"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim();
    let dismissed = act
        .and_then(|a| a.get("skip_prompt_dismissed"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let settings = val.get("app_settings");
    let font_size = settings
        .and_then(|s| s.get("font_size"))
        .and_then(|v| v.as_u64())
        .map(|n| n.clamp(13, 20) as u32)
        .unwrap_or(15);
    let theme = match settings
        .and_then(|s| s.get("theme"))
        .and_then(|v| v.as_str())
        .unwrap_or("system")
    {
        "light" => "light",
        "dark" => "dark",
        _ => "system",
    }
    .to_string();
    let ui_language = match settings
        .and_then(|s| s.get("ui_language"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
    {
        "zh-CN" => "zh-CN",
        "zh-TW" => "zh-TW",
        "zh-HK" => "zh-HK",
        _ => "",
    }
    .to_string();
    InitialUiState {
        should_show_onboard: key.is_empty() && !dismissed,
        has_license_key: !key.is_empty(),
        initial_font_size: font_size,
        initial_theme: theme,
        initial_ui_language: ui_language,
    }
}

fn resolve_default_data_dir() -> PathBuf {
    if let Some(env_dir) = std::env::var_os("APP_DATA_DIR") {
        let p = PathBuf::from(env_dir);
        if !p.as_os_str().is_empty() {
            return p;
        }
    }
    if let Some(sidecar_path) = resolve_sidecar_path() {
        if let Some(exe_dir) = sidecar_path.parent() {
            let mut roots = vec![exe_dir.to_path_buf()];
            if let Some(p1) = exe_dir.parent() {
                roots.push(p1.to_path_buf());
                if let Some(p2) = p1.parent() {
                    roots.push(p2.to_path_buf());
                    if let Some(p3) = p2.parent() {
                        roots.push(p3.to_path_buf());
                    }
                }
            }
            for root in roots {
                if root.join("models").join("macbert4csc-v1").join("model.onnx").is_file() {
                    return root.join("data");
                }
            }
        }
    }
    #[cfg(target_os = "windows")]
    if let Some(appdata) = std::env::var_os("APPDATA") {
        return PathBuf::from(appdata).join("SpellCheckerApp").join("data");
    }
    #[cfg(target_os = "macos")]
    if let Some(home) = std::env::var_os("HOME") {
        return PathBuf::from(home)
            .join("Library")
            .join("Application Support")
            .join("SpellCheckerApp")
            .join("data");
    }
    std::env::temp_dir().join("SpellCheckerApp").join("data")
}

fn find_free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|addr| addr.port())
        .unwrap_or(18765)
}

fn generate_session_token() -> String {
    let mut bytes = [0u8; 32];
    if getrandom::getrandom(&mut bytes).is_ok() {
        let mut out = String::with_capacity(64);
        for b in bytes {
            out.push_str(&format!("{:02x}", b));
        }
        return out;
    }
    panic!("无法生成加密随机本地会话 Token");
}

fn resolve_sidecar_path() -> Option<PathBuf> {
    let exe_dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let bin_name = if cfg!(target_os = "windows") {
        "spellchecker-backend.exe"
    } else {
        "spellchecker-backend"
    };
    let candidates = [
        exe_dir.join(bin_name),
        exe_dir.join("binaries").join(bin_name),
        exe_dir.join("binaries").join(if cfg!(target_os = "windows") {
            "spellchecker-backend-x86_64-pc-windows-msvc.exe"
        } else {
            "spellchecker-backend-aarch64-apple-darwin"
        }),
    ];
    for c in candidates {
        if c.is_file() {
            return Some(c);
        }
    }
    None
}

fn spawn_sidecar(port: u16, token: &str) -> Option<Child> {
    let sidecar_path = resolve_sidecar_path()?;
    let mut cmd = Command::new(&sidecar_path);
    cmd.args(["--host", "127.0.0.1", "--port", &port.to_string()])
        .env("LOCAL_SESSION_TOKEN", token)
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    // 若未显式传入环境变量（如用户在资源管理器双击启动），自动探测同级便携目录或开发工作区根目录
    if let Some(exe_dir) = sidecar_path.parent() {
        let mut root_candidates = vec![exe_dir.to_path_buf()];
        if let Some(p1) = exe_dir.parent() {
            root_candidates.push(p1.to_path_buf());
            if let Some(p2) = p1.parent() {
                root_candidates.push(p2.to_path_buf());
                if let Some(p3) = p2.parent() {
                    root_candidates.push(p3.to_path_buf());
                }
            }
        }
        if std::env::var_os("APP_MODELS_DIR").is_none() {
            for root in &root_candidates {
                let m = root.join("models");
                if m.join("macbert4csc-v1").join("model.onnx").is_file() {
                    cmd.env("APP_MODELS_DIR", &m);
                    break;
                }
            }
        }
        if std::env::var_os("APP_DATA_DIR").is_none() {
            for root in &root_candidates {
                if root.join("models").join("macbert4csc-v1").join("model.onnx").is_file() {
                    cmd.env("APP_DATA_DIR", root.join("data"));
                    break;
                }
            }
        }
        if std::env::var_os("APP_ENHANCEMENT_DIR").is_none() {
            let hint_path = exe_dir.join("enhancement_dir.txt");
            if let Ok(raw) = std::fs::read_to_string(&hint_path) {
                let cleaned = raw.trim_start_matches('\u{feff}').trim();
                if !cleaned.is_empty() {
                    cmd.env("APP_ENHANCEMENT_DIR", cleaned);
                }
            }
        }
        if std::env::var_os("APP_LLAMA_SERVER").is_none() {
            let llama_name = if cfg!(target_os = "windows") {
                "llama-server.exe"
            } else {
                "llama-server"
            };
            for root in &root_candidates {
                let l_portable = root.join("llama").join(llama_name);
                if l_portable.is_file() {
                    cmd.env("APP_LLAMA_SERVER", &l_portable);
                    break;
                }
                let l = root.join("tools").join("llama").join(llama_name);
                if l.is_file() {
                    cmd.env("APP_LLAMA_SERVER", &l);
                    break;
                }
            }
        }
    }

    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    cmd.spawn().ok()
}

fn stop_sidecar(state: &SidecarState) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut child) = guard.take() {
            #[cfg(target_os = "windows")]
            {
                // PyInstaller --onefile 包含引导父进程与子进程，使用 /T 清理整棵进程树
                let pid = child.id().to_string();
                let _ = Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid])
                    .creation_flags(CREATE_NO_WINDOW)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[tauri::command]
fn get_backend_info(state: State<'_, SidecarState>) -> BackendInfo {
    BackendInfo {
        port: state.port,
        token: state.token.clone(),
        should_show_onboard: state.should_show_onboard,
        has_license_key: state.has_license_key,
        initial_font_size: state.initial_font_size,
        initial_theme: state.initial_theme.clone(),
        initial_ui_language: state.initial_ui_language.clone(),
    }
}

fn is_allowed_external_url(url: &str) -> bool {
    const ALLOWED_PREFIXES: [&str; 2] = [
        "https://cineloom365.com",
        "https://github.com/cineloom365/hanproof-offline-releases",
    ];
    ALLOWED_PREFIXES.iter().any(|prefix| {
        if url == *prefix {
            return true;
        }
        match url.strip_prefix(prefix) {
            Some(rest) => rest.starts_with('/') || rest.starts_with('?') || rest.starts_with('#'),
            None => false,
        }
    })
}

#[cfg(target_os = "windows")]
unsafe fn shell_execute_exe(path: &str, args: &str) -> Result<(), String> {
    use std::os::windows::ffi::OsStrExt;
    extern "system" {
        fn ShellExecuteW(
            hwnd: *mut std::ffi::c_void,
            operation: *const u16,
            file: *const u16,
            parameters: *const u16,
            directory: *const u16,
            show_cmd: i32,
        ) -> isize;
    }
    let op: Vec<u16> = std::ffi::OsStr::new("open").encode_wide().chain(Some(0)).collect();
    let file: Vec<u16> = std::ffi::OsStr::new(path).encode_wide().chain(Some(0)).collect();
    let params: Vec<u16> = std::ffi::OsStr::new(args).encode_wide().chain(Some(0)).collect();
    let rc = ShellExecuteW(
        std::ptr::null_mut(),
        op.as_ptr(),
        file.as_ptr(),
        params.as_ptr(),
        std::ptr::null(),
        1,
    );
    if rc > 32 {
        Ok(())
    } else {
        Err(format!("启动升级包失败（错误码：{rc}）"))
    }
}

#[tauri::command]
fn apply_patch_and_exit(
    patch_path: String,
    app_handle: tauri::AppHandle,
    state: State<'_, SidecarState>,
) -> Result<(), String> {
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (patch_path, app_handle, state);
        return Err("当前平台暂不支持自动运行 Windows 升级包".to_string());
    }
    #[cfg(target_os = "windows")]
    {
        let allowed_root = std::env::temp_dir()
            .join("SpellCheckerApp_update")
            .canonicalize()
            .map_err(|_| "未找到有效的升级缓存目录".to_string())?;
        let candidate = PathBuf::from(patch_path.trim())
            .canonicalize()
            .map_err(|_| "升级包文件不存在或已失效".to_string())?;
        if !candidate.starts_with(&allowed_root) || !candidate.is_file() {
            return Err("已拦截非法的升级包路径".to_string());
        }
        let is_exe = candidate
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| e.eq_ignore_ascii_case("exe"))
            .unwrap_or(false);
        if !is_exe {
            return Err("升级包必须为 .exe 文件".to_string());
        }
        // 简单校验 PE 文件头（MZ）
        let mut magic = [0u8; 2];
        let mut f = std::fs::File::open(&candidate).map_err(|e| format!("无法读取升级包: {e}"))?;
        use std::io::Read;
        f.read_exact(&mut magic).map_err(|_| "升级包文件损坏".to_string())?;
        drop(f);
        if &magic != b"MZ" {
            return Err("升级包不是有效的 Windows 可执行文件".to_string());
        }

        // 先释放单实例互斥锁以便启动升级包；若用户在 UAC 中取消或启动失败，保留后端并重新持有互斥锁
        if let Ok(mut guard) = state.instance_guard.lock() {
            guard.take();
        }

        let exe_str = candidate
            .to_string_lossy()
            .trim_start_matches(r"\\?\")
            .to_string();
        let launch_res = unsafe { shell_execute_exe(&exe_str, "/SILENT /CLOSEAPPLICATIONS /SP-") };
        if let Err(err) = launch_res {
            if let Ok(mut guard) = state.instance_guard.lock() {
                if let Some(reacquired) = single_instance::acquire() {
                    *guard = Some(reacquired);
                }
            }
            return Err(err);
        }

        stop_sidecar(&state);
        app_handle.exit(0);
        Ok(())
    }
}

#[tauri::command]
fn open_external_url(url: String) -> Result<(), String> {
    let trimmed = url.trim();
    // 严格仅允许唤起系统默认浏览器访问作者博客、源码仓库或公开发布仓库 HTTPS 链接
    if !is_allowed_external_url(trimmed) {
        return Err("已拦截未授权的外部链接".to_string());
    }
    open::that(trimmed).map_err(|e| format!("无法打开默认浏览器: {e}"))
}

#[tauri::command]
fn pick_open_file() -> Option<String> {
    let file = rfd::FileDialog::new()
        .add_filter("支持文档", &["txt", "md", "markdown", "docx"])
        .add_filter("所有文件", &["*"])
        .pick_file()?;
    Some(file.to_string_lossy().to_string())
}

#[tauri::command]
fn pick_save_file(default_name: String) -> Option<String> {
    let lower = default_name.to_lowercase();
    let mut dlg = rfd::FileDialog::new().set_file_name(&default_name);
    if lower.ends_with(".html") || lower.ends_with(".htm") {
        dlg = dlg
            .add_filter("网页文档", &["html", "htm"])
            .add_filter("支持文档", &["html", "txt", "md", "markdown", "docx"]);
    } else if lower.ends_with(".json") {
        dlg = dlg
            .add_filter("规则备份文件", &["json"])
            .add_filter("所有文件", &["*"]);
    } else {
        dlg = dlg.add_filter("支持文档", &["txt", "md", "markdown", "docx", "html"]);
    }
    let file = dlg.save_file()?;
    Some(file.to_string_lossy().to_string())
}

#[tauri::command]
fn pick_gguf_file() -> Option<String> {
    let file = rfd::FileDialog::new()
        .add_filter("离线增强包", &["gguf"])
        .pick_file()?;
    Some(file.to_string_lossy().to_string())
}

#[tauri::command]
fn set_window_title(window: tauri::Window, title: String) {
    let _ = window.set_title(&title);
}

#[tauri::command]
fn show_main_window(window: tauri::Window) {
    let _ = window.show();
    let _ = window.set_focus();
}

#[cfg(target_os = "windows")]
mod single_instance {
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;

    const ERROR_ALREADY_EXISTS: u32 = 183;
    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const SW_SHOW: i32 = 5;
    const SW_RESTORE: i32 = 9;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateMutexW(attrs: *const c_void, initial_owner: i32, name: *const u16) -> *mut c_void;
        fn GetLastError() -> u32;
        fn CloseHandle(handle: *mut c_void) -> i32;
        fn GetCurrentProcessId() -> u32;
        fn OpenProcess(desired_access: u32, inherit_handle: i32, process_id: u32) -> *mut c_void;
        fn QueryFullProcessImageNameW(
            process: *mut c_void,
            flags: u32,
            exe_name: *mut u16,
            size: *mut u32,
        ) -> i32;
    }

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(callback: extern "system" fn(*mut c_void, isize) -> i32, lparam: isize) -> i32;
        fn GetWindowThreadProcessId(hwnd: *mut c_void, process_id: *mut u32) -> u32;
        fn GetWindowTextW(hwnd: *mut c_void, text: *mut u16, max_count: i32) -> i32;
        fn IsIconic(hwnd: *mut c_void) -> i32;
        fn ShowWindow(hwnd: *mut c_void, cmd_show: i32) -> i32;
        fn SetForegroundWindow(hwnd: *mut c_void) -> i32;
    }

    pub struct InstanceGuard(*mut c_void);

    unsafe impl Send for InstanceGuard {}
    unsafe impl Sync for InstanceGuard {}

    impl Drop for InstanceGuard {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    CloseHandle(self.0);
                }
            }
        }
    }

    fn is_same_app_process(pid: u32) -> bool {
        unsafe {
            let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if handle.is_null() {
                return false;
            }
            let mut buf = [0u16; 1024];
            let mut size = buf.len() as u32;
            let ok = QueryFullProcessImageNameW(handle, 0, buf.as_mut_ptr(), &mut size);
            CloseHandle(handle);
            if ok == 0 || size == 0 {
                return false;
            }
            let path = String::from_utf16_lossy(&buf[..size as usize]).to_lowercase();
            path.ends_with("\\spellcheckerapp.exe") || path == "spellcheckerapp.exe"
        }
    }

    extern "system" fn enum_find_window(hwnd: *mut c_void, lparam: isize) -> i32 {
        unsafe {
            let my_pid = GetCurrentProcessId();
            let mut pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, &mut pid);
            if pid == 0 || pid == my_pid {
                return 1;
            }
            let mut title_buf = [0u16; 256];
            let len = GetWindowTextW(hwnd, title_buf.as_mut_ptr(), title_buf.len() as i32);
            if len <= 0 {
                return 1;
            }
            let title = String::from_utf16_lossy(&title_buf[..len as usize]);
            if (title.starts_with("简校·离线版") || title.starts_with("簡校·離線版"))
                && is_same_app_process(pid)
            {
                let out = lparam as *mut *mut c_void;
                *out = hwnd;
                return 0;
            }
            1
        }
    }

    fn focus_existing_window() {
        unsafe {
            let mut found: *mut c_void = std::ptr::null_mut();
            EnumWindows(enum_find_window, (&mut found as *mut *mut c_void) as isize);
            if !found.is_null() {
                if IsIconic(found) != 0 {
                    ShowWindow(found, SW_RESTORE);
                } else {
                    ShowWindow(found, SW_SHOW);
                }
                SetForegroundWindow(found);
            }
        }
    }

    pub fn acquire() -> Option<InstanceGuard> {
        let name: Vec<u16> = std::ffi::OsStr::new("Local\\com.cineloom365.offline-proofreader.single-instance")
            .encode_wide()
            .chain(std::iter::once(0))
            .collect();
        unsafe {
            let handle = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
            if handle.is_null() {
                // 极端情况下创建互斥体失败不阻断正常启动
                return Some(InstanceGuard(std::ptr::null_mut()));
            }
            if GetLastError() == ERROR_ALREADY_EXISTS {
                CloseHandle(handle);
                focus_existing_window();
                return None;
            }
            Some(InstanceGuard(handle))
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod single_instance {
    use std::fs::{File, OpenOptions};
    use std::os::unix::io::AsRawFd;

    extern "C" {
        fn flock(fd: i32, operation: i32) -> i32;
    }

    const LOCK_EX: i32 = 2;
    const LOCK_NB: i32 = 4;

    pub struct InstanceGuard(#[allow(dead_code)] Option<File>);

    pub fn acquire() -> Option<InstanceGuard> {
        let dir = crate::resolve_default_data_dir();
        let _ = std::fs::create_dir_all(&dir);
        let path = dir.join(".instance.lock");
        let file = match OpenOptions::new().create(true).write(true).read(true).open(&path) {
            Ok(f) => f,
            Err(_) => return Some(InstanceGuard(None)),
        };
        let rc = unsafe { flock(file.as_raw_fd(), LOCK_EX | LOCK_NB) };
        if rc != 0 {
            return None;
        }
        Some(InstanceGuard(Some(file)))
    }
}

fn main() {
    // 严格单实例限制：若已有主窗口在运行，直接唤起并置顶已有窗口后退出
    let instance_guard = match single_instance::acquire() {
        Some(guard) => guard,
        None => return,
    };

    let data_dir = resolve_default_data_dir();
    #[cfg(target_os = "windows")]
    if std::env::var_os("WEBVIEW2_USER_DATA_FOLDER").is_none() {
        let wv_dir = data_dir.join("webview");
        if std::fs::create_dir_all(&wv_dir).is_ok() {
            std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", &wv_dir);
        }
    }

    let port = find_free_port();
    let token = generate_session_token();
    let init_ui = read_initial_ui_state(&data_dir);
    let child = spawn_sidecar(port, &token);

    let app = tauri::Builder::default()
        .manage(SidecarState {
            port,
            token,
            should_show_onboard: init_ui.should_show_onboard,
            has_license_key: init_ui.has_license_key,
            initial_font_size: init_ui.initial_font_size,
            initial_theme: init_ui.initial_theme,
            initial_ui_language: init_ui.initial_ui_language,
            child: Mutex::new(child),
            instance_guard: Mutex::new(Some(instance_guard)),
        })
        .setup(|app| {
            // 兜底保护：若前端因异常未及时调用 show_main_window，最多等待 4 秒强制显示窗口
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(4));
                if let Some(w) = handle.get_webview_window("main") {
                    if !w.is_visible().unwrap_or(true) {
                        let _ = w.show();
                    }
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_backend_info,
            open_external_url,
            apply_patch_and_exit,
            pick_open_file,
            pick_save_file,
            pick_gguf_file,
            set_window_title,
            show_main_window
        ])
        .build(tauri::generate_context!())
        .expect("启动桌面外壳失败");

    app.run(|app_handle, event| {
        if let RunEvent::ExitRequested { .. } | RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<SidecarState>() {
                stop_sidecar(&state);
            }
        }
    });
}
