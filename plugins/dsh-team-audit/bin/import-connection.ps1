Add-Type -AssemblyName System.Windows.Forms
$file = New-Object System.Windows.Forms.OpenFileDialog
$file.Filter = 'TeamMeeting connection (*.json)|*.json'
$file.Title = '选择 TeamMeeting 下载的接入配置'
if ($file.ShowDialog() -ne 'OK') { exit }
$folder = New-Object System.Windows.Forms.FolderBrowserDialog
$folder.Description = '选择允许自动采集的工程根目录'
if ($folder.ShowDialog() -ne 'OK') { exit }
& node (Join-Path $PSScriptRoot 'configure.mjs') $file.FileName $folder.SelectedPath
