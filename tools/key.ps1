<#
  Secure key wrapper for AnkiAuto (Windows).

  Stores the API key encrypted with DPAPI (current user, current machine) and
  injects it into the ankiauto child process only. Nothing is written in plain
  text, and the key never appears on a command line.

    .\tools\key.ps1 set          # once: prompts, encrypts to %APPDATA%\ankiauto\key.clixml
    .\tools\key.ps1 run build 教材.pdf --profile politics
    .\tools\key.ps1 status
    .\tools\key.ps1 clear
#>
# Deliberately no param() block: with one, PowerShell binds wrapper flags such
# as "-o" (ankiauto's --output) to its own common parameters and fails with
# "parameter name 'o' is ambiguous". Raw $args forwards every flag untouched.
$Command = if ($args.Count -gt 0) { [string]$args[0] } else { 'run' }
$Rest = @($args | Select-Object -Skip 1)
if ($Command -notin @('set', 'run', 'status', 'clear')) {
    Write-Host 'usage: key.ps1 {set|run|status|clear} [ankiauto arguments...]' -ForegroundColor Yellow
    exit 2
}

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:APPDATA 'ankiauto'
# Default lives in %APPDATA%; override with ANKIAUTO_KEY_FILE to keep it elsewhere.
$file = if ($env:ANKIAUTO_KEY_FILE) { $env:ANKIAUTO_KEY_FILE } else { Join-Path $dir 'key.clixml' }
$exe = Join-Path (Split-Path -Parent $PSScriptRoot) 'ankiauto.cmd'

function Test-KeyFile {
    if (-not (Test-Path $file)) {
        Write-Host "no key saved; run:  .\tools\key.ps1 set" -ForegroundColor Yellow
        exit 1
    }
}

switch ($Command) {
    'set' {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $file) | Out-Null
        $secure = Read-Host -AsSecureString 'API key (input hidden)'
        $credential = New-Object System.Management.Automation.PSCredential('ankiauto', $secure)
        # Export-Clixml encrypts a SecureString with DPAPI: same user + machine only.
        $credential | Export-Clixml -Path $file

        # Tighten to the current user. Non-fatal: some hosts deny ACL writes, and
        # %APPDATA% is already user-scoped by inheritance.
        try {
            $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
            $acl = New-Object System.Security.AccessControl.FileSecurity
            $acl.SetAccessRuleProtection($true, $false)
            $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
                $identity, 'FullControl', 'Allow')
            $acl.SetAccessRule($rule)
            Set-Acl -Path $file -AclObject $acl
        }
        catch {
            Write-Warning "could not tighten file permissions (kept default inheriting ACL): $($_.Exception.Message)"
        }

        $check = Import-Clixml -Path $file
        if ($check.GetNetworkCredential().Password.Length -eq 0) {
            throw 'saved key is empty; run set again'
        }

        Write-Host "saved encrypted: $file" -ForegroundColor Green
        Write-Host "use:  .\tools\key.ps1 run build 教材.pdf --profile politics"
    }
    'run' {
        Test-KeyFile
        $credential = Import-Clixml -Path $file
        $hadKey = Test-Path Env:\ANKIAUTO_API_KEY
        $previousKey = if ($hadKey) { $env:ANKIAUTO_API_KEY } else { $null }
        $env:ANKIAUTO_API_KEY = $credential.GetNetworkCredential().Password
        try {
            & $exe @Rest
            exit $LASTEXITCODE
        }
        finally {
            if ($hadKey) {
                $env:ANKIAUTO_API_KEY = $previousKey
            }
            else {
                Remove-Item Env:\ANKIAUTO_API_KEY -ErrorAction SilentlyContinue
            }
        }
    }
    'status' {
        if (Test-Path $file) {
            $info = Get-Item $file
            Write-Host "key present: $($info.FullName)  ($($info.Length) bytes, modified $($info.LastWriteTime))"
        }
        else {
            Write-Host 'no key saved'
        }
    }
    'clear' {
        if (Test-Path $file) {
            Remove-Item $file -Force
            Write-Host 'key removed'
        }
        else {
            Write-Host 'nothing to remove'
        }
    }
}
