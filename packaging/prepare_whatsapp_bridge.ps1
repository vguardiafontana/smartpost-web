$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Version = "26.15.0"
$NodeRoot = Join-Path $Root "build\node-wa"
$Zip = Join-Path $NodeRoot "node-v$Version-win-x64.zip"
$Extracted = Join-Path $NodeRoot "node-v$Version-win-x64"
$Target = Join-Path $Root "build\whatsapp_bridge"
$Source = Join-Path $Root "whatsapp_bridge"
$Expected = "879421a4c4fc4c77a55c8e12ac1e1dadb3c4d4a52292d89d86a853468ba97f53"

New-Item -ItemType Directory -Force -Path $NodeRoot,$Target | Out-Null
if (-not (Test-Path -LiteralPath $Zip)) {
    $Part = $Zip + ".part"
    Invoke-WebRequest "https://nodejs.org/dist/v$Version/node-v$Version-win-x64.zip" -OutFile $Part
    if ((Get-FileHash -LiteralPath $Part -Algorithm SHA256).Hash -ne $Expected) {
        throw "SHA256 incorrecto en la descarga de Node.js."
    }
    Move-Item -LiteralPath $Part -Destination $Zip
}
if ((Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -ne $Expected) {
    throw "SHA256 incorrecto en el ZIP local de Node.js."
}
if (-not (Test-Path -LiteralPath (Join-Path $Extracted "node.exe"))) {
    Expand-Archive -LiteralPath $Zip -DestinationPath $NodeRoot -Force
}
$Node = Join-Path $Extracted "node.exe"
$Npm = Join-Path $Extracted "node_modules\npm\bin\npm-cli.js"
if ((& $Node --version) -ne "v$Version") { throw "Versión de Node inesperada." }
$PreviousPath = $env:Path
try {
    $env:Path = $Extracted + [IO.Path]::PathSeparator + $PreviousPath
    & $Node $Npm --prefix $Source ci --omit=dev
    if ($LASTEXITCODE) { throw "No se pudieron instalar las dependencias fijadas del puente." }
    & $Node $Npm --prefix $Source test
    if ($LASTEXITCODE) { throw "Fallaron las pruebas del puente de WhatsApp." }
}
finally {
    $env:Path = $PreviousPath
}

Get-ChildItem -LiteralPath $Source -File | Where-Object { $_.Name -match '\.mjs$|^package(-lock)?\.json$' } |
    Copy-Item -Destination $Target -Force
# Node se distribuye una sola vez: el ejecutable de Playwright ya es la misma versión.
Copy-Item -LiteralPath (Join-Path $Extracted "LICENSE") -Destination (Join-Path $Target "NODE-LICENSE.txt") -Force
$modules = Join-Path $Target "node_modules"
if (Test-Path -LiteralPath $modules) {
    $resolved = (Resolve-Path -LiteralPath $modules).Path
    if ($resolved -ne (Join-Path $Root "build\whatsapp_bridge\node_modules")) { throw "Destino de limpieza inválido." }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $Source "node_modules") -Destination $Target -Recurse -Force
$Output = foreach ($item in (Get-Content -LiteralPath (Join-Path $Source 'package-lock.json') -Raw | ConvertFrom-Json -AsHashtable).packages.GetEnumerator()) {
    if ($item.Key) {
        $item.Key + " " + $item.Value.version + " " + $item.Value.license + " " + $item.Value.resolved
    }
}
$Output | Set-Content -LiteralPath (Join-Path $Target "THIRD-PARTY.txt") -Encoding UTF8
Write-Host "Puente de WhatsApp listo en $Target."
