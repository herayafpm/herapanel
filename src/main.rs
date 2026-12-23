mod host;
mod log;
mod management;
mod mfa;
mod plan;
mod web;

fn run() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [cmd] if cmd == "serve" => web::serve(),
        [cmd] if cmd == "init-demo" => web::demo(),
        [cmd] if cmd == "doctor" => host::check(),
        [cmd, path] if cmd == "plan" || cmd == "matrix" => {
            let input = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
            let output = if cmd == "matrix" { plan::matrix(&input)? } else { plan::compile(&input)? };
            println!("{output}");
            Ok(())
        }
        _ => {
            Err("Usage: hera doctor | hera plan <sites.json> | hera matrix <lab.json> | hera init-demo | hera serve".into())
        }
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
