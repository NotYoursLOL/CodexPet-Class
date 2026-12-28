param([string]$Output = (Join-Path $PSScriptRoot 'bin'))
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$dir=(New-Item -ItemType Directory -Path $Output -Force).FullName
$source = Join-Path $PSScriptRoot 'src'
$img=[Drawing.Image]::FromFile((Join-Path $source 'dragon.png'))
$ico=Join-Path $dir 'dragon.ico'
$png=Join-Path $dir 'avatar.png'
$sizes=16,20,24,32,40,48,64,96,128,256
$writer=[IO.BinaryWriter]::new([IO.File]::Create($ico))
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$sizes.Count)
    $offset=6+16*$sizes.Count
    $parts=@()
    foreach ($size in $sizes) {
        $bitmap=[Drawing.Bitmap]::new($size,$size)
        $g=[Drawing.Graphics]::FromImage($bitmap)
        $g.InterpolationMode='HighQualityBicubic'
        $g.PixelOffsetMode='HighQuality'
        $g.DrawImage($img,0,0,$size,$size)
        $g.Dispose()
        $stream=[IO.MemoryStream]::new()
        $bitmap.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
        $bytes=$stream.ToArray()
        if ($size -eq 128) { [IO.File]::WriteAllBytes($png,$bytes) }
        $stream.Dispose()
        $bitmap.Dispose()
        $parts+=,$bytes
        $writer.Write([byte]($size%256))
        $writer.Write([byte]($size%256))
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([int]$bytes.Length)
        $writer.Write([int]$offset)
        $offset+=$bytes.Length
    }
    foreach ($part in $parts){$writer.Write([byte[]]$part)}
} finally { $writer.Dispose(); $img.Dispose() }
$compiler="$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$files=Get-ChildItem -LiteralPath $source -Filter '*.cs'
& $compiler /nologo /utf8output /codepage:65001 /optimize+ /nowarn:0649 /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll "/resource:$png,avatar.png" "/win32icon:$ico" /target:winexe "/out:$dir\CodexPet.exe" @($files.FullName)
if ($LASTEXITCODE) { throw 'CodexPet build failed' }
