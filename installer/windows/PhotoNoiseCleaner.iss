#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B1A1CC92-66D4-4B12-A8AA-7BFBC7F2B93A}
AppName=Photo Noise Cleaner
AppVersion={#AppVersion}
AppPublisher=Tobias Klein
DefaultDirName={autopf}\Photo Noise Cleaner
DefaultGroupName=Photo Noise Cleaner
UninstallDisplayIcon={app}\PhotoNoiseCleaner.exe
OutputDir=dist
OutputBaseFilename=PhotoNoiseCleaner-{#AppVersion}-Setup
ArchitecturesInstallIn64BitMode=x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "stage\PhotoNoiseCleaner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "stage\nind-denoise\*"; DestDir: "{app}\nind-denoise"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "stage\exiftool\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\flatpak\io.github.tobias_klein.PhotoNoiseCleaner.svg"; DestDir: "{app}"; DestName: "PhotoNoiseCleaner.svg"; Flags: ignoreversion

[Icons]
Name: "{group}\Photo Noise Cleaner"; Filename: "{app}\PhotoNoiseCleaner.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Photo Noise Cleaner"; Filename: "{app}\PhotoNoiseCleaner.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\PhotoNoiseCleaner.exe"; Description: "Launch Photo Noise Cleaner"; Flags: postinstall nowait skipifsilent
