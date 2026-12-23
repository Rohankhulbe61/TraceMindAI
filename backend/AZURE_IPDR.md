# Azure IPDR deployment

The main-branch Azure workflow downloads GeoLite2 City and ASN during the
private image build using a BuildKit secret. The license key is not embedded
in the image. GeoLite2 databases are refreshed on each workflow run.
Restrict registry access and comply with MaxMind's GeoLite2 license and
attribution requirements.

Repository Actions secrets required

- MAXMIND_LICENSE_KEY
- ABUSEIPDB_API_KEY
- VIRUSTOTAL_API_KEY
- IPINFO_TOKEN
- MAPTILER_API_KEY

The workflow configures the four runtime provider secrets in Azure Container
Apps and references them from environment variables. External reputation
lookups are enabled for analyst-initiated checks. MapTiler's browser map key
is returned to authenticated clients. Restrict it to your frontend origins.

For a local Azure Docker build use BuildKit with
`--secret id=maxmind_key,env=MAXMIND_BUILD_KEY` and set the environment
variable securely first. Do not put keys in build arguments or commit them.

The deployment workflow verifies the image's local GeoLite lookup and checks
the Azure revision's secret references. Provider credentials are not verified
by making live reputation requests. Rotate credentials shared in chat and
update the corresponding Actions secrets before production use.
