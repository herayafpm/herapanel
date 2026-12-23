use std::path::Path;

fn main() {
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
