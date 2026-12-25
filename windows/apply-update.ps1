# PT2VHF Mesh Analyzer: atualizador externo (#276), no padrao do PT2VHF SAT Tool v1.10.2.
# Chamado pelo app so depois de conferir tamanho e SHA-256 do pacote baixado de www.pt2vhf.com.
# Windows 10/11. Os dados do usuario ficam em %LOCALAPPDATA%\PT2VHF-Mesh-Analyzer e nunca sao tocados.
param(
    [int]$WaitPid,
    [string]$Package,
    [string]$Destination,
    [string]$Executable,
    [ValidateSet('Portable','Setup')][string]$Mode,
    [string]$Version = ''
)
$ErrorActionPreference = 'Stop'
$resultFile = Join-Path $env:TEMP 'PT2VHF-Mesh-Analyzer-update-result.txt'
$setupLog = Join-Path $env:TEMP 'PT2VHF-Mesh-Analyzer-setup.log'
$helperLog = Join-Path $env:TEMP 'PT2VHF-Mesh-Analyzer-update-helper.log'
$status = 'erro'
$detail = ''
function Write-Step([string]$text) {
    try { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text" | Out-File -FilePath $helperLog -Append -Encoding UTF8 } catch { }
}
Write-Step "inicio: modo=$Mode versao=$Version pid=$WaitPid destino=$Destination exe=$Executable pacote=$Package"
# Um atualizador por vez: o segundo sai sem instalar, sem resultado e sem reabrir; o primeiro reabre o programa.
$updaterMutex = New-Object System.Threading.Mutex($false, 'PT2VHF_Mesh_Analyzer_Updater')
$owned = $false
try { $owned = $updaterMutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) {
    Write-Step "outro atualizador ja esta rodando; este sai sem instalar"
    exit 0
}
# O programa reaberto e um PyInstaller onefile independente: nao herda a pasta _MEI do antigo.
Get-ChildItem Env: | Where-Object { $_.Name -like '_PYI_*' -or $_.Name -eq '_MEIPASS2' } |
    ForEach-Object { [Environment]::SetEnvironmentVariable($_.Name, $null, 'Process') }
$env:PYINSTALLER_RESET_ENVIRONMENT = '1'

function Get-Descendants([int]$root) {
    # Instantaneo da arvore enquanto o app ainda existe (PIDs dos filhos e netos, ex.: WebView2).
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Select-Object ProcessId, ParentProcessId)
    $found = New-Object System.Collections.Generic.List[int]
    $queue = New-Object System.Collections.Generic.Queue[int]
    $queue.Enqueue($root)
    while ($queue.Count -gt 0) {
        $p = $queue.Dequeue()
        foreach ($c in $all) {
            # O proprio atualizador e filho do app (Popen): sem esta exclusao ele se esperaria e se encerraria.
            if ([int]$c.ProcessId -eq $PID) { continue }
            if ($c.ParentProcessId -eq $p -and -not $found.Contains([int]$c.ProcessId)) {
                $found.Add([int]$c.ProcessId); $queue.Enqueue([int]$c.ProcessId)
            }
        }
    }
    return $found
}

function Wait-Exit([int[]]$pids, [int]$seconds) {
    for ($i = 0; $i -lt $seconds; $i++) {
        $alive = @($pids | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
        if ($alive.Count -eq 0) { return @() }
        Start-Sleep -Seconds 1
    }
    return @($pids | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
}

function Get-ExeHolders {
    # PyInstaller onefile: o carregador (processo PAI do app) continua segurando o EXE por alguns segundos.
    if (-not $Executable) { return @() }
    $name = [IO.Path]::GetFileNameWithoutExtension($Executable)
    return @(Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object {
        $_.Id -ne $PID -and $_.Path -and
        [string]::Equals([IO.Path]::GetFullPath($_.Path), [IO.Path]::GetFullPath($Executable), [StringComparison]::OrdinalIgnoreCase)
    } | Select-Object -ExpandProperty Id)
}

function Get-InnoExitMeaning([int]$code) {
    switch ($code) {
        1 { 'o instalador nao iniciou; o programa pode ainda estar aberto' }
        2 { 'cancelado antes de instalar' }
        3 { 'erro fatal ao preparar a proxima etapa' }
        4 { 'erro fatal durante a instalacao' }
        5 { 'falha ao preparar a instalacao (arquivo em uso)' }
        6 { 'instalador encerrado a forca' }
        7 { 'falha ao preparar a instalacao' }
        8 { 'reinicio do Windows necessario antes de instalar' }
        default { 'erro desconhecido' }
    }
}

try {
    $children = @(Get-Descendants $WaitPid)
    Write-Step "processos do app a esperar: $((@($WaitPid) + $children) -join ',') (atualizador: $PID)"
    $left = Wait-Exit (@($WaitPid) + $children) 90
    Write-Step "app encerrado; restantes: $($left -join ',')"
    if ($left.Count -gt 0) {
        # Somente processos que eram filhos do Mesh Analyzer; nunca de outros programas.
        foreach ($id in $left) {
            if ($id -ne $WaitPid -and $id -ne $PID) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
        }
        $left = Wait-Exit $left 15
        if ($left -contains $WaitPid) {
            # A atualizacao ja foi aprovada e conferida: o app antigo travado ao sair e encerrado.
            Write-Step "app nao fechou em 105 s; encerrando o processo $WaitPid"
            Stop-Process -Id $WaitPid -Force -ErrorAction SilentlyContinue
            $left = Wait-Exit @($WaitPid) 15
            if ($left -contains $WaitPid) { throw 'O PT2VHF Mesh Analyzer nao fechou a tempo. Feche-o e instale manualmente.' }
        }
    }
    $holders = @(Get-ExeHolders)
    if ($holders.Count -gt 0) {
        Write-Step "aguardando o carregador liberar o EXE: $($holders -join ',')"
        $holders = @(Wait-Exit $holders 30)
        foreach ($id in $holders) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 1
    }
    if ($Mode -eq 'Setup') {
        if (-not (Test-Path -LiteralPath $Package -PathType Leaf)) { throw 'Instalador ausente.' }
        $setupArgs = @('/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/CLOSEAPPLICATIONS', '/OTA', "/LOG=`"$setupLog`"")
        if ($Destination) { $setupArgs += "/DIR=`"$Destination`"" }
        $code = -1
        for ($attempt = 1; $attempt -le 2; $attempt++) {
            Write-Step "instalador: tentativa $attempt"
            # Sem -Wait: ele espera tambem os filhos, e o Setup /OTA reabre o programa como filho. Espera so o instalador.
            $p = Start-Process -FilePath $Package -ArgumentList $setupArgs -PassThru
            $null = $p.Handle   # guarda o handle para o ExitCode ficar disponivel
            if (-not $p.WaitForExit(1800000)) { throw 'Instalador nao terminou em 30 minutos.' }
            $code = $p.ExitCode
            Write-Step "instalador: codigo $code"
            # 1 = Setup nao iniciou (ex.: AppMutex ainda presente); 5 = arquivo em uso. Nova tentativa apos 5 s.
            if ($code -eq 0 -or ($code -ne 1 -and $code -ne 5)) { break }
            Start-Sleep -Seconds 5
        }
        if ($code -ne 0) {
            $last = ''
            if (Test-Path -LiteralPath $setupLog) {
                $last = (Get-Content -LiteralPath $setupLog -Tail 3 -ErrorAction SilentlyContinue) -join ' | '
            }
            throw "Instalador terminou com codigo $code ($(Get-InnoExitMeaning $code)). Ultima etapa: $last (log: $setupLog)"
        }
    } else {
        if (-not (Test-Path -LiteralPath $Package -PathType Leaf) -or
            -not $Package.EndsWith('.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'EXE portatil verificado nao encontrado.'
        }
        if (-not $Executable.EndsWith('.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'Destino nao e o EXE portatil.'
        }
        $backup = $Executable + '.previous'
        if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Force }
        if (Test-Path -LiteralPath $Executable) {
            Copy-Item -LiteralPath $Executable -Destination $backup -Force
        }
        $copied = $false
        for ($i = 0; $i -lt 10 -and -not $copied; $i++) {
            try { Copy-Item -LiteralPath $Package -Destination $Executable -Force; $copied = $true }
            catch { Start-Sleep -Seconds 2 }
        }
        if (-not $copied) {
            if (Test-Path -LiteralPath $backup) { Copy-Item -LiteralPath $backup -Destination $Executable -Force }
            throw 'Nao foi possivel substituir o EXE portatil (arquivo em uso).'
        }
    }
    $status = 'ok'
    $detail = "Atualizado para a versao $Version."
} catch {
    $detail = $_.Exception.Message
} finally {
    "$status`n$Version`n$detail" | Out-File -FilePath $resultFile -Encoding UTF8
    Write-Step "resultado: $status $detail"
    # O Setup (/OTA) abre o programa novo. Se em 15 s nada abriu na pasta, o atualizador abre o EXE mais recente.
    $running = $false
    if ($Mode -eq 'Setup' -and $status -eq 'ok' -and $Destination) {
        for ($i = 0; $i -lt 15 -and -not $running; $i++) {
            Start-Sleep -Seconds 1
            $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
                $_.Name -like 'PT2VHF-Mesh-Analyzer*' -and $_.Path -and
                $_.Path.StartsWith($Destination, [System.StringComparison]::OrdinalIgnoreCase)
            }).Count -gt 0
        }
        Write-Step "programa aberto pelo instalador: $running"
    }
    if (-not $running) {
        $launch = $Executable
        if ($Mode -eq 'Setup' -or -not ($launch -and (Test-Path -LiteralPath $launch))) {
            if ($Destination) {
                $newest = Get-ChildItem -LiteralPath $Destination -Filter 'PT2VHF-Mesh-Analyzer*.exe' -File -ErrorAction SilentlyContinue |
                    Where-Object { $_.Name -notlike '*Setup*' } |
                    Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
                if ($newest) { $launch = $newest }
            }
        }
        if ($launch -and (Test-Path -LiteralPath $launch)) {
            Write-Step "abrindo: $launch"
            Start-Process -FilePath $launch -WorkingDirectory (Split-Path -Parent $launch)
        } else {
            Write-Step "nenhum executavel encontrado para abrir"
        }
    }
}
