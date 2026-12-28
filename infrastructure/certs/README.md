# Extra CA certificates (optional, local only)

Docker builds trust every `*.crt` file in this folder. Use it only when something on your
computer re-signs HTTPS traffic, for example antivirus "HTTPS scanning" (AVG, Avast).
Without it, `uv` and `npm` inside containers fail with "invalid peer certificate: UnknownIssuer".

`*.crt` files here are ignored by git. CI and the server don't need any.

Export your antivirus root certificate (PowerShell):

```powershell
$c = Get-ChildItem Cert:\LocalMachine\Root | Where-Object { $_.Subject -like '*AVG Web/Mail Shield Root*' } | Select-Object -First 1
$b64 = [Convert]::ToBase64String($c.RawData, 'InsertLineBreaks')
[IO.File]::WriteAllText("$PWD\infrastructure\certs\local-antivirus-ca.crt", "-----BEGIN CERTIFICATE-----`n$b64`n-----END CERTIFICATE-----`n")
```
