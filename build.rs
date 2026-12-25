use std::fs;
use std::path::{Path, PathBuf};

fn collect_ui_assets(dir: &Path, base: &str, out: &mut Vec<(String, PathBuf)>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let name = entry.file_name();
        let rel = if base.is_empty() {
            name.to_string_lossy().into_owned()
        } else {
            format!("{base}/{}", name.to_string_lossy())
        };
        if path.is_dir() {
            collect_ui_assets(&path, &rel, out);
        } else if path.is_file() {
            out.push((rel, path));
        }
    }
}

fn generate_ui_assets() {
    println!("cargo:rerun-if-changed=ui/app.js");
    println!("cargo:rerun-if-changed=ui/index.html");
    println!("cargo:rerun-if-changed=ui/assets");
    let manifest = std::env::var("CARGO_MANIFEST_DIR").expect("manifest dir");
    let assets = Path::new(&manifest).join("ui").join("assets");
    let mut files = Vec::new();
    collect_ui_assets(&assets, "", &mut files);
    files.sort();
    let mut code = String::from("pub static UI_ASSETS: &[(&str, &[u8])] = &[\n");
    for (rel, abs) in files {
        code.push_str(&format!(
            "    ({:?}, include_bytes!({:?})),\n",
            rel,
            abs.to_string_lossy()
        ));
    }
    code.push_str("];\n");
    let out = PathBuf::from(std::env::var("OUT_DIR").expect("out dir"));
    fs::write(out.join("ui_assets.rs"), code).expect("write ui assets");
}

fn main() {
    generate_ui_assets();
    println!("cargo:rerun-if-changed=build.rs");
    // Only the Windows GNU build links the system winsqlite3.dll through a local import library.
    // Linux, macOS and CI use bundled SQLite and need nothing here.
    if std::env::var("TARGET").as_deref() == Ok("x86_64-pc-windows-gnu") {
        let tools = Path::new(env!("CARGO_MANIFEST_DIR")).join(".tools");
        let library = tools.join("libsqlite3.a");
        println!("cargo:rerun-if-changed={}", library.display());
        if !library.exists() {
            panic!(
                "Build Windows GNU membutuhkan import library untuk winsqlite3.dll di {}. \
                 Buat berkas itu atau bangun di Linux/macOS. Lihat docs/REFERENSI.md, bagian \
                 'Build Windows GNU dengan toolchain lokal'.",
                library.display()
            );
        }
        println!("cargo:rustc-link-search=native={}", tools.display());
    }
}
