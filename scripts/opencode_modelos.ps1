<#
Ejecucion de OpenCode con salto automatico entre modelos gratuitos (dot-source desde los scripts).

Por que existe: cuando un modelo gratuito agota su cuota ("Free usage limit reached", 429, rate limit)
`opencode run` NO termina ni emite un evento de error: se queda colgado sin salida. Mirar solo el codigo
de salida no basta. Esta funcion lanza opencode con --print-logs, vigila el stderr buscando el error
del modelo (stream error) y, si aparece (o si no hay actividad en -SinEventosSeg), mata el proceso y
sigue con el siguiente modelo de la lista.

  . "$PSScriptRoot\opencode_modelos.ps1"
  $r = Invoke-OpencodeConFallback -Raiz $raiz -Carpeta $carpeta -Modelos $Modelos `
          -ArgsBase @("run","--agent","delegado",...) -Mensaje "Ejecuta la tarea ..."
  # $r.Modelo (null si ninguno funciono) | $r.Codigo | $r.Intentos | $r.CuotaAgotada
#>

# Modelos gratuitos de OpenCode, en orden de preferencia (opencode models | grep free).
# Al final, respaldo local (LM Studio en 192.168.2.15, ver opencode.jsonc global) para cuando
# los 9 anteriores agoten su cuota el mismo dia (verificado 2026-10-31).
$script:ModelosGratuitos = @(
    "opencode/big-pickle",
    "opencode/deepseek-v4.1-flash-free",
    "opencode/glm-5.3-flash-free",
    "opencode/mimo-v2.6-flash-free",
    "opencode/nemotron-3-ultra-free",
    "opencode/nemotron-3.5-super-vl-free",
    "opencode/nemotron-3.5-lightning-free",
    "opencode/beam-free",
    "opencode/flint-40b-free",
    "lmstudio/qwen2.5-coder-7b-instruct"
)

function Get-OpencodeExe {
    $shim = (Get-Command opencode -CommandType Application | Select-Object -First 1).Source
    $real = Join-Path (Split-Path $shim -Parent) "node_modules\opencode-ai\bin\opencode.exe"
    if (Test-Path $real) { return $real }
    return $shim
}

function Stop-ArbolProceso([int]$ProcId) {
    cmd.exe /c "taskkill /PID $ProcId /T /F >nul 2>&1"
}

function Invoke-OpencodeConFallback {
    param(
        [Parameter(Mandatory)][string]$Raiz,
        [Parameter(Mandatory)][string]$Carpeta,
        [Parameter(Mandatory)][string[]]$ArgsBase,   # empieza en "run"; sin -m ni mensaje
        [Parameter(Mandatory)][string]$Mensaje,
        [string[]]$Modelos = $script:ModelosGratuitos,
        [int]$SinEventosSeg = 240,                   # sin crecer eventos.jsonl ni errores.log
        [int]$MaxSeg = 3600
    )
    # Error de stream del modelo principal (el titulo usa small_model y puede fallar sin afectar la tarea).
    $patronFallo = 'level=ERROR.*message="stream error".*small=false'
    $patronCuota = 'usage limit|rate.?limit|quota|too many requests|\b429\b|insufficient|credits?|exceeded'

    $exe = Get-OpencodeExe
    $eventos = Join-Path $Carpeta "eventos.jsonl"
    $errores = Join-Path $Carpeta "errores.log"
    $intentos = New-Object System.Collections.Generic.List[object]
    $resultado = [ordered]@{ Modelo = $null; Codigo = 1; Intentos = @(); CuotaAgotada = $false }

    foreach ($modelo in $Modelos) {
        $a = @($ArgsBase) + @("-m", $modelo, "--print-logs", $Mensaje)
        $linea = ($a | ForEach-Object { '"' + ($_ -replace '"', '\"') + '"' }) -join " "
        Remove-Item $eventos, $errores -ErrorAction SilentlyContinue
        $p = Start-Process -FilePath $exe -ArgumentList $linea -WorkingDirectory $Raiz -NoNewWindow `
            -PassThru -RedirectStandardOutput $eventos -RedirectStandardError $errores
        $t0 = Get-Date; $ultimo = Get-Date; $tam = -1
        $motivo = $null; $cuota = $false
        while (-not $p.HasExited) {
            Start-Sleep -Seconds 3
            $n = 0
            foreach ($f in $eventos, $errores) { if (Test-Path $f) { $n += (Get-Item $f).Length } }
            if ($n -ne $tam) { $tam = $n; $ultimo = Get-Date }
            $fallo = if (Test-Path $errores) { Select-String -Path $errores -Pattern $patronFallo | Select-Object -Last 1 }
            if ($fallo) {
                $motivo = "error del modelo: " + (($fallo.Line -replace '^.*error\.error=', '') -replace '^(.{0,200}).*$', '$1')
                $cuota = $fallo.Line -match $patronCuota
                break
            }
            if (((Get-Date) - $ultimo).TotalSeconds -gt $SinEventosSeg) { $motivo = "sin actividad $SinEventosSeg s"; break }
            if (((Get-Date) - $t0).TotalSeconds -gt $MaxSeg) { $motivo = "tiempo maximo $MaxSeg s"; break }
        }
        if ($motivo) { Stop-ArbolProceso $p.Id; $null = $p.WaitForExit(5000) }
        else { $p.WaitForExit() }
        $codigo = if ($motivo) { 1 } else { $p.ExitCode }

        $sesion = $null
        foreach ($l in Get-Content -Encoding utf8 $eventos -ErrorAction SilentlyContinue) {
            if (-not $l.Trim().StartsWith("{")) { continue }
            try { $ev = $l | ConvertFrom-Json } catch { continue }
            if ($ev.sessionID) { $sesion = $ev.sessionID; break }
        }
        $intentos.Add([ordered]@{ modelo = $modelo; codigo = $codigo; sesion = $sesion; motivo = $motivo; cuota = $cuota })
        if (-not $motivo -and $codigo -eq 0 -and $sesion) {
            $resultado.Modelo = $modelo; $resultado.Codigo = 0
            $resultado.Intentos = $intentos.ToArray(); return [pscustomobject]$resultado
        }
        $resultado.Codigo = $codigo
        Write-Host "modelo $modelo descartado ($(if ($motivo) { $motivo } else { "codigo $codigo" })); probando el siguiente"
    }
    $resultado.CuotaAgotada = @($intentos | Where-Object { $_.cuota }).Count -eq $intentos.Count -and $intentos.Count -gt 0
    $resultado.Intentos = $intentos.ToArray(); return [pscustomobject]$resultado
}
