# PSScriptAnalyzer settings for the Packer provisioning scripts (#3063).
# The packer-lint CI job applies these settings to every .ps1 file in the
# scripts and gcp/scripts trees. Any finding fails the job.
@{
    Severity     = @('Error', 'Warning', 'Information')
    ExcludeRules = @(
        # Packer runs these scripts over WinRM and shows the host stream as the
        # build log. The scripts return no pipeline output, so Write-Host is the
        # correct stream for progress messages.
        'PSAvoidUsingWriteHost'
    )
}
