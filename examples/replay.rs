//! Exercise the production gateway and clients with a disposable loopback peer.
use anyhow::Result;
use house_bot::{Settings, run};

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mut settings = Settings::load()?;
    settings.loopback(std::env::args().nth(1).expect("simulator port").parse()?)?;
    if std::env::args().nth(2).as_deref() == Some("--report") {
        return house_bot::Bot::new(settings).await?.send_report().await;
    }
    run(settings, |id| println!("{id}")).await
}
