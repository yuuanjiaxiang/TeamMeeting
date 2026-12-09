Add-Type -AssemblyName System.Windows.Forms
$folder = New-Object System.Windows.Forms.FolderBrowserDialog
$folder.Description = 'Select the CPD platform installation directory'
if ($folder.ShowDialog() -ne 'OK') { exit }
& python (Join-Path $PSScriptRoot 'reporter.py') --configure $folder.SelectedPath
