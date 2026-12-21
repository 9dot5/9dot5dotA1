#Requires -Version 5.1
<#
.SYNOPSIS
Applies this repository's Ansible configuration to the local host with ansible-pull (ADR-0025).

.DESCRIPTION
Run on the host itself (PC Alentejo), from a clone of this repository. It:
  - creates C:\ProgramData\9dot5dotA1\monitoring and \monitoring-secrets (secrets: owner, SYSTEM and Administrators only);
  - creates any missing password file with a random value; values are never printed;
  - builds the Ansible runner image from ansible\runner;
  - in that image, clones the branch and runs ansible-playbook. This is the
    pull model of ADR-0025, the same as ansible-pull, written out so each step is visible.
The monitoring and aigw roles run against the host's Podman. The agent_docs role (ADR-0048) runs on its own, in
two containers: the first clones the branch into a volume and has the network but no folder of the host; the second
runs the play with the folders mounted and no network, and has neither the Podman socket, the monitoring network nor
the secrets folder. It reads a private manifest and the folders named in -AgentDocsRoots. With -Check it also mounts
those folders read-only and prints the diff.

The first run is a break-glass session under ADR-0033: record it in the access register.

.PARAMETER Branch
Branch to apply. Default: main. For the agent_docs role another branch is accepted only with -Check.

.PARAMETER Rebuild
Rebuild the runner image even if it exists.

.PARAMETER Tags
Roles to apply: monitoring, aigw, agent_docs. Default: monitoring, so a plain run is unchanged. The aigw role needs its three parameters below. The agent_docs role runs on its own (it cannot be combined with monitoring or aigw) and needs -AgentDocsManifest and -AgentDocsRoots.

.PARAMETER AigwConfig
Windows path of aigw.yaml (consumer key hashes). Required when the aigw role runs. Mounted read-only.

.PARAMETER AigwSecrets
Windows path of the provider keys file (secrets.env). Required when the aigw role runs. Mounted read-only.

.PARAMETER AigwDns
DNS resolvers for the aigw container (optional). Recommended: public resolvers, because Podman's internal DNS is unreliable for cloud API names.

.PARAMETER AigwOllamaUrl
Ollama as the Podman machine reaches it (the Tailscale address). Required when the aigw role runs.

.PARAMETER AgentDocsManifest
Windows path of the private manifest for the agent_docs role (ADR-0048). It stays outside the repository. Required when agent_docs runs. Its folder is mounted read-only.

.PARAMETER AgentDocsRoots
Folders the agent_docs role may write under, as Windows paths. Each entry may hold several folders separated by commas. Required when agent_docs runs. Paths with whitespace are refused.

.PARAMETER Check
Preview only, for the agent_docs role: the folders are mounted read-only, nothing is written and the diff is printed. Only with agent_docs; not supported with monitoring or aigw.
#>
[CmdletBinding()]
param(
    [string]$RepoUrl = 'https://github.com/9dot5/9dot5dotA1.git',
    [string]$Branch = 'main',
    [switch]$Rebuild,
    [ValidateSet('monitoring', 'aigw', 'agent_docs')][string[]]$Tags = @('monitoring'),
    [string]$AigwConfig,
    [string]$AigwSecrets,
    [string]$AigwOllamaUrl,
    [string[]]$AigwDns = @(),
    [string]$AgentDocsManifest,
    [string[]]$AgentDocsRoots = @(),
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
$runnerImage = 'localhost/9dot5-ansible-runner:2.21.5'
$dataRoot = Join-Path $env:ProgramData '9dot5dotA1'
$configDir = Join-Path $dataRoot 'monitoring'
$secretsDir = Join-Path $dataRoot 'monitoring-secrets'
# The same folders as the Podman machine sees them.
$configDirVm = '/mnt/c/ProgramData/9dot5dotA1/monitoring'
$secretsDirVm = '/mnt/c/ProgramData/9dot5dotA1/monitoring-secrets'

# The Windows path (X:\...) as the Podman machine sees it (C:\ is /mnt/c).
function ConvertTo-VmPath([string]$WindowsPath) {
    if ($WindowsPath -notmatch '^[A-Za-z]:\\') { throw "Use a local absolute path (for example C:\...): $WindowsPath" }
    return '/mnt/' + $WindowsPath.Substring(0, 1).ToLower() + $WindowsPath.Substring(2).Replace('\', '/')
}

$podmanRoles = @($Tags | Where-Object { $_ -ne 'agent_docs' })
if (($Tags -contains 'agent_docs') -and $podmanRoles.Count -gt 0) {
    throw 'Run the agent_docs role on its own: it runs without the network and without the Podman socket, which the other roles need.'
}
if ($Check -and -not ($Tags -contains 'agent_docs')) { throw '-Check is supported for the agent_docs role only.' }
if (($Tags -contains 'agent_docs') -and -not $Check -and $Branch -cne 'main') {
    throw 'An agent_docs apply reads main (ADR-0048 decision 7). Use -Check to preview another branch.'
}

if (-not (Get-Command podman -ErrorAction SilentlyContinue)) { throw 'podman is not installed.' }
& podman info --format '{{.Host.Arch}}' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'The Podman machine is not running. Start it with: podman machine start' }

if ($podmanRoles.Count -gt 0) {
    # 1. Folders ---------------------------------------------------------------------
    New-Item -ItemType Directory -Force -Path $configDir, $secretsDir | Out-Null
    & icacls $secretsDir /inheritance:r /grant "${env:USERNAME}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $secretsDir" }

    # 2. Passwords (created once, never printed) -------------------------------------
    foreach ($name in 'elastic_password', 'kibana_system_password', 'grafana_admin_password') {
        $path = Join-Path $secretsDir $name
        if (-not (Test-Path -LiteralPath $path)) {
            $bytes = New-Object byte[] 24
            [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
            $value = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
            [IO.File]::WriteAllText($path, $value)
            Write-Host "Created $name in $secretsDir."
        }
    }

    # 3. Network the runner joins to reach Elasticsearch -----------------------------
    & podman network exists monitoring
    if ($LASTEXITCODE -ne 0) {
        & podman network create monitoring | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'podman network create failed' }
    }
}

# 4. Runner image ----------------------------------------------------------------
& podman image exists $runnerImage
if ($Rebuild -or $LASTEXITCODE -ne 0) {
    & podman build -t $runnerImage (Join-Path $PSScriptRoot '..\runner')
    if ($LASTEXITCODE -ne 0) { throw 'podman build of the runner failed' }
}

# 5. ansible-pull ----------------------------------------------------------------
# podman info returns a URL (unix:///run/podman/podman.sock); a bind mount needs the bare path.
$socket = ''
if ($podmanRoles.Count -gt 0) {
    $socket = (& podman info --format '{{.Host.RemoteSocket.Path}}').Trim() -replace '^unix://', ''
    if (-not $socket) { throw 'Could not find the Podman socket path.' }
}

# aigw files are mounted read-only at their VM paths; the role gets those paths and the Ollama address
# as variables, so no path or address is stored in the repository (it is public).
$extra = @()
$mounts = @()
if ($Tags -contains 'aigw') {
    foreach ($p in @($AigwConfig, $AigwSecrets, $AigwOllamaUrl)) {
        if (-not $p) { throw 'The aigw role needs -AigwConfig, -AigwSecrets and -AigwOllamaUrl.' }
    }
    foreach ($f in @($AigwConfig, $AigwSecrets)) {
        if (-not (Test-Path -LiteralPath $f -PathType Leaf)) { throw "Missing file: $f" }
    }
    # The VM path is built from a local absolute path (X:\...); a relative or UNC path would give a wrong one.
    $AigwConfig = (Resolve-Path -LiteralPath $AigwConfig).ProviderPath
    $AigwSecrets = (Resolve-Path -LiteralPath $AigwSecrets).ProviderPath
    foreach ($f in @($AigwConfig, $AigwSecrets)) {
        if ($f -notmatch '^[A-Za-z]:\\') { throw "Use a local absolute path (for example C:\...): $f" }
    }
    $cfgVm = '/mnt/' + $AigwConfig.Substring(0, 1).ToLower() + $AigwConfig.Substring(2).Replace('\', '/')
    $secVm = '/mnt/' + $AigwSecrets.Substring(0, 1).ToLower() + $AigwSecrets.Substring(2).Replace('\', '/')
    $mounts += @('-v', "${cfgVm}:${cfgVm}:ro", '-v', "${secVm}:${secVm}:ro")
    $extra += @('-e', "aigw_config_file=$cfgVm", '-e', "aigw_secrets_file=$secVm", '-e', "aigw_ollama_url=$AigwOllamaUrl")
    # Windows PowerShell 5.1 drops unescaped quotes when it passes arguments to a native program.
    # powershell -File passes -AigwDns a,b as one string, so split it here.
    $AigwDns = @($AigwDns | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
    if ($AigwDns.Count -gt 0) { $extra += @('-e', (('{"aigw_dns":' + (ConvertTo-Json -InputObject @($AigwDns) -Compress) + '}') -replace '"', '\"')) }
}

# agent_docs: the manifest folder is mounted read-only unless it is a root (the root mount already covers it);
# the roots are read-only only in check mode. A path with whitespace cannot be passed as a key=value extra var.
# A comma cannot survive the split below, so a folder with a comma in its name is refused because it becomes two entries.
# The backup folder is restricted like the secrets folder: the originals are private, and C:\ProgramData is
# readable by every local account by default.
$backupDir = ''
if ($Tags -contains 'agent_docs') {
    $roots = @($AgentDocsRoots | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
    if (-not $AgentDocsManifest -or $roots.Count -eq 0) {
        throw 'The agent_docs role needs -AgentDocsManifest and at least one -AgentDocsRoots folder.'
    }
    if (-not (Test-Path -LiteralPath $AgentDocsManifest -PathType Leaf)) { throw "Missing manifest: $AgentDocsManifest" }
    $manifestFull = (Resolve-Path -LiteralPath $AgentDocsManifest).ProviderPath
    foreach ($p in @($manifestFull) + $roots) {
        if ($p -match '\s') { throw "Paths with whitespace cannot be passed to the agent_docs role: $p" }
    }
    $manifestVm = ConvertTo-VmPath $manifestFull
    $manifestDirVm = ConvertTo-VmPath (Split-Path -Parent $manifestFull)
    $rootVms = @()
    foreach ($r in $roots) {
        if (-not (Test-Path -LiteralPath $r -PathType Container)) { throw "Missing folder: $r" }
        $resolvedRoot = (Resolve-Path -LiteralPath $r).ProviderPath
        if ($resolvedRoot -match '^[A-Za-z]:\\?$') { throw "A whole drive cannot be an agent_docs root: $r" }
        $rootVms += ConvertTo-VmPath $resolvedRoot
    }
    $rootMode = ''
    if ($Check) { $rootMode = ':ro' }
    foreach ($v in $rootVms) { $mounts += @('-v', "${v}:${v}$rootMode") }
    # Podman rejects two mounts on one destination, so a manifest folder that is a root is not mounted again.
    $manifestDirKey = $manifestDirVm.TrimEnd('/')
    $manifestIsRoot = @($rootVms | Where-Object { $_.TrimEnd('/') -eq $manifestDirKey }).Count -gt 0
    # The mount is read-only; the module also refuses any target inside the manifest folder.
    if (-not $manifestIsRoot) { $mounts += @('-v', "${manifestDirVm}:${manifestDirVm}:ro") }
    $extra += @('-e', "agent_docs_manifest=$manifestVm", '-e', "agent_docs_roots=$($rootVms -join ',')")
    if ($Check) {
        $extra += @('--check', '--diff')
    } else {
        $backupDir = Join-Path $dataRoot 'agent-docs\backups'
        New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
        & icacls $backupDir /inheritance:r /grant "${env:USERNAME}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "icacls failed on $backupDir" }
        $backupVm = ConvertTo-VmPath $backupDir
        $mounts += @('-v', "${backupVm}:${backupVm}")
        $extra += @('-e', "agent_docs_backup_dir=$backupVm")
    }
}

$podmanArgs = @()
if ($podmanRoles.Count -gt 0) {
    $podmanArgs = @('--network', 'monitoring', '-v', "${socket}:/run/podman/podman.sock",
        '-v', "${configDirVm}:${configDirVm}", '-v', "${secretsDirVm}:${secretsDirVm}")
}
$tagList = $Tags -join ','
if ($Tags -contains 'agent_docs') {
    # Two containers. The first has the network and no folder of the host: it only clones the branch into a
    # volume. The second runs the play with the folders mounted and no network, so nothing that a branch
    # runs can send their content anywhere.
    $srcVolume = 'agent-docs-src-' + [guid]::NewGuid().ToString('N')
    $clone = 'git clone --quiet --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" /work/repo'
    $docsPlay = 'cd /work/repo/ansible && ansible-playbook --limit alentejo --tags "$ANSIBLE_TAGS" site.yml "$@"'
    $cloneExit = 1
    $playExit = 1
    try {
        & podman run --rm -v "${srcVolume}:/work" -e "REPO_URL=$RepoUrl" -e "REPO_BRANCH=$Branch" $runnerImage sh -c $clone
        $cloneExit = $LASTEXITCODE
        if ($cloneExit -eq 0) {
            & podman run --rm --network none -v "${srcVolume}:/work:ro" @mounts `
                -e ANSIBLE_CONFIG=/work/repo/ansible/ansible.cfg -e "ANSIBLE_TAGS=$tagList" `
                $runnerImage sh -c $docsPlay sh @extra
            $playExit = $LASTEXITCODE
        }
    } finally {
        & podman volume exists $srcVolume
        if ($LASTEXITCODE -eq 0) { & podman volume rm --force $srcVolume | Out-Null }
    }
    if ($cloneExit -ne 0) { throw "git clone of $Branch failed with exit code $cloneExit" }
    if ($playExit -ne 0) { throw "The Ansible run failed with exit code $playExit" }
} else {
    $play = 'git clone --quiet --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" /work/repo && cd /work/repo/ansible && ansible-playbook --limit alentejo --tags "$ANSIBLE_TAGS" site.yml "$@"'

    & podman run --rm @podmanArgs @mounts `
        -e ANSIBLE_CONFIG=/work/repo/ansible/ansible.cfg `
        -e "REPO_URL=$RepoUrl" -e "REPO_BRANCH=$Branch" -e "ANSIBLE_TAGS=$tagList" `
        $runnerImage `
        sh -c $play sh @extra
    if ($LASTEXITCODE -ne 0) { throw "The Ansible run failed with exit code $LASTEXITCODE" }
}

Write-Host ''
if ($Tags -contains 'monitoring') {
    Write-Host 'Done. Kibana http://127.0.0.1:5601 (user elastic), Grafana http://127.0.0.1:3000 (user admin).'
    Write-Host "Passwords are the files in $secretsDir. The audit ingest key is $secretsDir\audit-sink.token."
}
if ($Tags -contains 'agent_docs') {
    if ($Check) { Write-Host 'Agent documents checked; nothing was written.' }
    else { Write-Host "Agent documents applied. Originals are in $backupDir." }
}
