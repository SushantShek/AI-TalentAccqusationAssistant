# Corporate root CA (local only)

If your network inspects TLS (a corporate proxy), container builds and containers cannot verify
HTTPS sites until they trust your proxy's root certificate.

Put the **public** root certificate here as PEM, for example `corp-ca.crt`:

```powershell
Get-ChildItem Cert:\CurrentUser\Root\<thumbprint> | ForEach-Object { "-----BEGIN CERTIFICATE-----`n" + [Convert]::ToBase64String($_.RawData, 'InsertLineBreaks') + "`n-----END CERTIFICATE-----" } | Set-Content -Encoding ascii infra\certs\corp-ca.crt
```

- Certificate files in this folder are git-ignored; only this README is tracked.
- They are not part of the normal build contexts (`backend/`, `frontend/`). `docker-compose.yml`
  passes this folder to the Dockerfiles as the named context `corpca`, and the Dockerfiles append
  any `*.crt` found there to the image's system trust store.
- With no certificate here the builds behave exactly as before.
- Never put a private key here.
