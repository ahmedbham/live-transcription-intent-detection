# Access the private Azure demo

The deployed app is reachable only from the `csr-assist` virtual network. If your
computer already has a VPN or other route to that network and resolves the app's
private DNS name, open
`https://ltid-csr-assist-ff7334.azurewebsites.net/.auth/login/aad` directly.
Otherwise, the Windows steps below use the running `jumpbox` VM and Azure Bastion
as a temporary SOCKS proxy. No public app or SSH endpoint is needed.

You need Azure CLI with the `bastion` extension, an Azure identity allowed to use
the Bastion and VM, the VM's SSH key, and Microsoft Edge. Use the same Microsoft
Entra account that is authorized for the app. Tenant policy or conditional access
may require additional sign-in or administrator approval.

## 1. Open a Bastion tunnel

In PowerShell, sign in if necessary and select the subscription:

```powershell
az login --tenant 16b3c013-d300-468d-ac64-7eda0820b6d3
az account set --subscription ff7334d0-eb34-46ca-88de-b9f88f7687c4
az extension add --name bastion
az network bastion tunnel --resource-group decision-rg --name csr-assist-bastion `
  --target-resource-id "/subscriptions/ff7334d0-eb34-46ca-88de-b9f88f7687c4/resourceGroups/decision-rg/providers/Microsoft.Compute/virtualMachines/jumpbox" `
  --resource-port 22 --port 50122 --timeout 3600
```

Wait for `Tunnel is ready` and leave this window open. The tunnel expires after
the configured timeout.

## 2. Open the SSH proxy

In a second PowerShell window, make a restricted temporary copy of the key and
start the proxy. The original key is not changed.

```powershell
$key = Join-Path $env:TEMP ("ltid-jumpbox-{0}.pem" -f [guid]::NewGuid().ToString("N"))
Copy-Item -LiteralPath "$env:USERPROFILE\Downloads\jumpbox_key.pem" -Destination $key
icacls $key /inheritance:r | Out-Null
icacls $key /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R)" | Out-Null
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 `
  -D 127.0.0.1:50123 -p 50122 -i $key azureuser@127.0.0.1
```

Leave this window open as well. SSH may ask you to verify the VM's host key on
first connection; stop and investigate if it reports an unexpected host-key change.
Once connected, the command normally stays quiet.

## 3. Sign in and run the demo

In a third PowerShell window, start a separate Edge profile that routes requests
through the SSH proxy. Edge resolves the app hostname through the proxy:

```powershell
$edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
$profile = Join-Path $env:TEMP ("ltid-edge-{0}" -f [guid]::NewGuid().ToString("N"))
& $edge "--user-data-dir=$profile" "--proxy-server=socks5://127.0.0.1:50123" `
  --new-window "https://ltid-csr-assist-ff7334.azurewebsites.net/.auth/login/aad?post_login_redirect_uri=%2F"
```

Sign in with the authorized account. Select a recording, then choose **Play and
analyze**. The client shows the transcript, detected intent, retrieved fictional
guidance, a link to its source, and elapsed time. The server processes its own
audio stream: pausing or seeking playback does not control analysis. Only
synthetic recordings and fictional guidance are supported.

For live audio, allow microphone access, choose one microphone and the first speaker
under **Live conversation**, and select **Start live**. For each synthetic speech
turn, select **Customer** or **CSR**, pause, and wait for the ready confirmation
before speaking. All audio is attributed to the selected speaker; overlapping
speech cannot be separated. The browser does not capture a phone call or system
audio automatically, and the app does not play the input. Stop manually or wait for the two-minute limit;
pending speech and results get up to 10 seconds to finish. The transcript remains
in the page until another live session or page close. The application does not
save it, but configured Azure services process the audio and text according to
their own data-handling policies.

If live capture runs without a transcript, check the **Microphone input level**
and progress line before changing the intent configuration:

| Observation | Check |
|---|---|
| Silent/very-quiet warning while speaking | Headset mute/boom, Windows microphone input volume, selected input; compare with the built-in microphone. |
| Frames sent increase but server received stays zero | Private proxy and live connection; acknowledgments appear every 50 frames (about one second). |
| Meter moves and server frames increase, but speech segments stay zero | The captured signal has not passed VAD; sound or noise is not necessarily recognizable speech. |
| Speech segments increase but transcript turns do not | Speech was submitted to transcription; service completion is not yet confirmed. |

These are diagnostic distinctions, not proof of a specific device or service
fault. The meter and counters do not save audio or transcripts.

If Edge cannot connect, check that both terminal commands are still running and
that the VM is running. From a third PowerShell window, this checks the proxy
path; a `302` indicates that the private sign-in endpoint redirected to Entra:

```powershell
curl.exe --socks5-hostname 127.0.0.1:50123 --noproxy "" --max-time 30 `
  --output NUL --write-out "%{http_code}`n" `
  "https://ltid-csr-assist-ff7334.azurewebsites.net/.auth/login/aad"
```

Close the separate Edge window and press Ctrl+C in both tunnel windows when done.
In the SSH window, remove the temporary key copy:

```powershell
icacls $key /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(F)" | Out-Null
Remove-Item -LiteralPath $key -Force
```

The separate Edge profile remains in the temporary directory until removed by the
user or normal system cleanup. The app authentication credential expires on
December 31, 2026 and must be rotated before then.
