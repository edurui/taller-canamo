//! Only accept stable, versioned Windows installers from the application's own release channel.
pub fn valid_release(version: &str, url: &str, signature: &str) -> bool {
    version.split('.').count() == 3
        && version.split('.').all(|part| part.parse::<u64>().is_ok_and(|n| n.to_string() == part))
        && !signature.trim().is_empty()
        && url == format!("https://github.com/edurui/taller-canamo/releases/download/v{version}/Taller-Canamo-{version}-Windows-x64.exe")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_versioned_windows_installer_on_the_expected_channel_is_allowed() {
        let url = "https://github.com/edurui/taller-canamo/releases/download/v0.9.3/Taller-Canamo-0.9.3-Windows-x64.exe";
        assert!(valid_release("0.9.3", url, "signature"));
        assert!(!valid_release("0.9.3", url, ""));
        assert!(!valid_release("0.9.4", url, "signature"));
        for changed in [
            url.replace("https:", "http:"),
            url.replace("github.com", "github.com.example.org"),
            url.replace("/edurui/", "/another/"),
            url.replace("v0.9.3", "v0.9.2"),
            url.replace("Windows-x64", "Windows-arm64"),
            format!("{url}?redirect=true"),
        ] {
            assert!(!valid_release("0.9.3", &changed, "signature"));
        }
        for version in ["..", "0.9.3-rc.1", "0.9.3+1", "0.9.03", "0.9.3/other"] {
            assert!(!valid_release(
                version,
                &url.replace("0.9.3", version),
                "signature"
            ));
        }
    }
}
