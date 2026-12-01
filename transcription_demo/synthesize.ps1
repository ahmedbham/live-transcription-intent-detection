param(
    [Parameter(Mandatory = $true)][string]$InputFile,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$synth = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $voices = @($synth.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name })
    if ($voices.Count -lt 2) { throw 'At least two installed speech voices are required.' }
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    $records = Get-Content -Raw -Encoding utf8 -LiteralPath $InputFile | ConvertFrom-Json
    foreach ($record in $records) {
        foreach ($part in @(
            @{ name = 'opening'; voice = $voices[0]; text = 'Hello, thank you for calling. How can I help you today?' },
            @{ name = 'question'; voice = $voices[1]; text = $record.question },
            @{ name = 'closing'; voice = $voices[0]; text = 'Thank you. Let me check that for you.' }
        )) {
            $synth.SelectVoice($part.voice)
            $synth.SetOutputToWaveFile((Join-Path $OutputDirectory "$($record.id)-$($part.name).wav"), $format)
            $synth.Speak($part.text)
            $synth.SetOutputToNull()
        }
    }
}
finally { $synth.Dispose() }
