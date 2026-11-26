use serde::Serialize;
use std::process::Command;
use sysinfo::Disks;

#[derive(Serialize, Clone)]
pub struct DiskStatus {
    pub total_bytes: u64,
    pub free_bytes: u64,
    pub used_bytes: u64,
    pub free_percent: f64,
}

/// Free bytes on `/` from `df -k /`, the same number the guard reads
/// (Python `shutil.disk_usage("/").free`). sysinfo's figure counts purgeable
/// space and is higher, so it is not used for free space.
pub fn df_free_bytes() -> Option<u64> {
    let out = Command::new("/bin/df").args(["-k", "/"]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    parse_df_available(&String::from_utf8_lossy(&out.stdout))
}

/// The "Available" column (1K blocks) of the first data row of `df -k` output.
fn parse_df_available(text: &str) -> Option<u64> {
    let line = text.lines().nth(1)?;
    let cols: Vec<&str> = line.split_whitespace().collect();
    let kb: u64 = cols.get(3)?.parse().ok()?;
    Some(kb * 1024)
}

/// Disk status for the user's data volume. Free space comes from `df -k /` so it
/// matches the guard; total comes from sysinfo (data volume, else the biggest disk).
pub fn status() -> DiskStatus {
    let disks = Disks::new_with_refreshed_list();
    let chosen = disks
        .iter()
        .find(|d| d.mount_point().to_string_lossy() == "/System/Volumes/Data")
        .or_else(|| disks.iter().max_by_key(|d| d.total_space()));
    let (total, sys_free) = chosen.map(|d| (d.total_space(), d.available_space())).unwrap_or((0, 0));
    let free = df_free_bytes().unwrap_or(sys_free).min(if total > 0 { total } else { u64::MAX });
    let used = total.saturating_sub(free);
    let pct = if total == 0 { 0.0 } else { (free as f64 / total as f64) * 100.0 };
    DiskStatus { total_bytes: total, free_bytes: free, used_bytes: used, free_percent: pct }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_df_output() {
        let text = "Filesystem   1024-blocks      Used Available Capacity iused ifree %iused  Mounted on\n/dev/disk3s1s1   971350180  15000000  68000000    19%  400000 680000000    0%   /\n";
        assert_eq!(parse_df_available(text), Some(68_000_000 * 1024));
        assert_eq!(parse_df_available("garbage"), None);
    }
}
