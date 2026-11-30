# Test-only TLS for 127.0.0.1. Nothing is imported into a certificate store.
using namespace System
using namespace System.IO
using namespace System.Net
using namespace System.Security.Cryptography
using namespace System.Security.Cryptography.X509Certificates

param([Parameter(Mandatory)][string] $OutputDirectory)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$dir = [Path]::GetFullPath($OutputDirectory)
if (-not [Path]::GetFileName($dir).StartsWith('gtn-reconnect-', [StringComparison]::Ordinal)) {
    throw 'TLS credentials are only issued into a private reconnect-test directory.'
}

$caKey = [RSA]::Create(2048)
$serverKey = [RSA]::Create(2048)
$ca = $null
$server = $null
try {
    $sha = [HashAlgorithmName]::SHA256
    $padding = [RSASignaturePadding]::Pkcs1
    $from = [DateTimeOffset]::UtcNow.AddHours(-1)
    $until = $from.AddDays(2)
    $caRequest = [CertificateRequest]::new('CN=GTN Reconnect Probe CA', $caKey, $sha, $padding)
    $caRequest.CertificateExtensions.Add([X509BasicConstraintsExtension]::new($true, $true, 0, $true))
    $caRequest.CertificateExtensions.Add([X509KeyUsageExtension]::new([X509KeyUsageFlags]::KeyCertSign, $true))
    $caRequest.CertificateExtensions.Add([X509SubjectKeyIdentifierExtension]::new($caRequest.PublicKey, $false))
    $ca = $caRequest.CreateSelfSigned($from, $until)

    $request = [CertificateRequest]::new('CN=127.0.0.1', $serverKey, $sha, $padding)
    $san = [SubjectAlternativeNameBuilder]::new()
    $san.AddIpAddress([IPAddress]::Loopback)
    $request.CertificateExtensions.Add($san.Build())
    $request.CertificateExtensions.Add([X509BasicConstraintsExtension]::new($false, $false, 0, $true))
    $request.CertificateExtensions.Add([X509KeyUsageExtension]::new([X509KeyUsageFlags]::DigitalSignature, $true))
    $request.CertificateExtensions.Add([X509SubjectKeyIdentifierExtension]::new($request.PublicKey, $false))
    $request.CertificateExtensions.Add([X509AuthorityKeyIdentifierExtension]::CreateFromCertificate($ca, $true, $false))
    $purposes = [OidCollection]::new()
    [void] $purposes.Add([Oid]::new('1.3.6.1.5.5.7.3.1'))
    $request.CertificateExtensions.Add([X509EnhancedKeyUsageExtension]::new($purposes, $false))
    $server = $request.Create($ca, $from, $until.AddHours(-1), [RandomNumberGenerator]::GetBytes(16))
    [File]::WriteAllText([Path]::Combine($dir, 'ca.pem'), $ca.ExportCertificatePem())
    [File]::WriteAllText([Path]::Combine($dir, 'server.pem'), $server.ExportCertificatePem())
    [File]::WriteAllText([Path]::Combine($dir, 'server-key.pem'), $serverKey.ExportPkcs8PrivateKeyPem())
} finally {
    if ($null -ne $server) { $server.Dispose() }
    if ($null -ne $ca) { $ca.Dispose() }
    $serverKey.Dispose()
    $caKey.Dispose()
}
