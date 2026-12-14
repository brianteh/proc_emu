# keep_awake.ps1 — hold a Windows "system required" power request while a
# LibreLane run is in flight.
#
# Why: a long DRT suspended the flow twice. On 2026-12-14 the laptop slept at
# ~01:12 with the SRAM harden in DRT iteration 1; the container's wall clock ran
# 15 h while its CPU ran ~1 h, its log and per-iteration reports stood still, and
# the run looked wedged (OpenROAD at 385 % CPU after wake, `[DRT-0218]` in
# error.log). WSL processes do not keep Windows awake, so this holds
# ES_SYSTEM_REQUIRED (and the display in this variant is NOT requested) until
# the process is killed.
#
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\keep_awake.ps1
#
# The request ends when this process exits; check with `powercfg /requests`.

Add-Type -Namespace Win32 -Name Power -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern uint SetThreadExecutionState(uint esFlags);
'@

$ES_CONTINUOUS       = 0x80000000
$ES_SYSTEM_REQUIRED  = 0x00000001

# 0x80000001 = ES_CONTINUOUS | ES_SYSTEM_REQUIRED.  Written as one uint32
# literal: `-bor` on these two values yields a negative Int32, which the
# [uint32] parameter of SetThreadExecutionState refuses.
$flags = [uint32]2147483649

try {
    $prev = [Win32.Power]::SetThreadExecutionState($flags)
} catch {
    Write-Error "keep-awake: SetThreadExecutionState threw: $_"
    exit 1
}
if ($prev -eq 0) {
    Write-Error "keep-awake: SetThreadExecutionState failed (last error $([Runtime.InteropServices.Marshal]::GetLastWin32Error()))"
    exit 1
}
Write-Host "keep-awake: ES_SYSTEM_REQUIRED held (pid $PID); kill this process to release"

while ($true) {
    Start-Sleep -Seconds 60
    [void][Win32.Power]::SetThreadExecutionState($flags)
}
