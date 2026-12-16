fn main() {
    if std::env::var("TARGET").unwrap() == "x86_64-pc-windows-gnu" {
        println!(
            "cargo:rustc-link-search=native={}/.tools",
            env!("CARGO_MANIFEST_DIR")
        );
    }
}
