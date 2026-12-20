use anyhow::Result;
use house_bot::{Settings, run};

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    if let Err(err) = dotenvy::dotenv()
        && !err.not_found()
    {
        anyhow::bail!("Cannot load .env");
    }
    let settings = Settings::load()?;
    if std::env::args().nth(1).as_deref() == Some("--check") {
        println!("Configuration and Google signing key valid. No connections made.");
        return Ok(());
    }
    run(settings, |_| {}).await
}
