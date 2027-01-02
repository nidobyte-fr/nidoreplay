; Installateur : pour la personne connectée, sans droits d'administrateur.
; Appelé par construire.py avec /DVERSION, /DNUMBERS, /DSOURCE, /DOUTPUT et /DICON.
Unicode true
SetCompressor /SOLID lzma
!include MUI2.nsh
!include LogicLib.nsh
!include x64.nsh
!include WinVer.nsh

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\NidoReplay"
!define RUN "Software\Microsoft\Windows\CurrentVersion\Run"

Name "NidoReplay"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\NidoReplay"
RequestExecutionLevel user
ManifestDPIAware true
VIProductVersion "${NUMBERS}"
VIAddVersionKey "ProductName" "NidoReplay"
VIAddVersionKey "FileDescription" "Installation de NidoReplay"
VIAddVersionKey "CompanyName" "Nidobyte"
VIAddVersionKey "LegalCopyright" "Nidobyte, licence MIT"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\NidoReplay.exe"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "French"
!insertmacro MUI_LANGUAGE "English"

LangString AUTO ${LANG_FRENCH} "Démarrer avec Windows"
LangString AUTO ${LANG_ENGLISH} "Start with Windows"
LangString DESK ${LANG_FRENCH} "Raccourci sur le Bureau"
LangString DESK ${LANG_ENGLISH} "Desktop shortcut"
LangString AUTO_HELP ${LANG_FRENCH} "Conseillé : les nouveaux épisodes sont cherchés et téléchargés sans ouvrir NidoReplay."
LangString AUTO_HELP ${LANG_ENGLISH} "Recommended: new episodes are found and downloaded without opening NidoReplay."
LangString OLD ${LANG_FRENCH} "NidoReplay demande Windows 10 ou 11, en 64 bits."
LangString OLD ${LANG_ENGLISH} "NidoReplay needs 64-bit Windows 10 or 11."
LangString BUSY ${LANG_FRENCH} "NidoReplay est encore ouvert. Quittez-le par son icône près de l'horloge, puis recommencez."
LangString BUSY ${LANG_ENGLISH} "NidoReplay is still running. Quit it from its icon near the clock, then try again."
LangString DATA ${LANG_FRENCH} "Effacer aussi vos abonnements, votre historique et vos réglages ? Vos vidéos ne sont pas touchées."
LangString DATA ${LANG_ENGLISH} "Also delete your subscriptions, history and settings? Your videos are not touched."

; Arrête l'application installée et retire ses fichiers ; les données sont ailleurs.
!macro CLEAR UN
Function ${UN}Clear
  ${If} ${FileExists} "$INSTDIR\NidoReplay.exe"
    ExecWait '"$INSTDIR\NidoReplay.exe" --quitter' $0
    ${If} $0 = 1
      MessageBox MB_ICONEXCLAMATION "$(BUSY)" /SD IDOK
      SetErrorLevel 2
      Abort
    ${EndIf}
  ${EndIf}
  RMDir /r "$INSTDIR\Lib"
  RMDir /r "$INSTDIR\DLLs"
  RMDir /r "$INSTDIR\code"
  RMDir /r "$INSTDIR\ffmpeg"
  RMDir /r "$INSTDIR\licences"
  Delete "$INSTDIR\*.dll"
  Delete "$INSTDIR\NidoReplay.exe"
FunctionEnd
!macroend
!insertmacro CLEAR ""
!insertmacro CLEAR "un."

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "$(OLD)" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "NidoReplay"
  SectionIn RO
  Call Clear
  SetOutPath "$INSTDIR"
  File /r "${SOURCE}/*"
  WriteUninstaller "$INSTDIR\Desinstaller.exe"
  CreateShortcut "$SMPROGRAMS\NidoReplay.lnk" "$INSTDIR\NidoReplay.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "NidoReplay"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "Publisher" "Nidobyte"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\NidoReplay.exe"
  WriteRegStr HKCU "${KEY}" "URLInfoAbout" "https://github.com/nidobyte-fr/nidoreplay"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Desinstaller.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Desinstaller.exe" /S'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  SectionGetSize 0 $0
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" $0
SectionEnd

Section "$(AUTO)" Auto
  WriteRegStr HKCU "${RUN}" "NidoReplay" '"$INSTDIR\NidoReplay.exe" --discret'
SectionEnd

Section /o "$(DESK)" Desk
  CreateShortcut "$DESKTOP\NidoReplay.lnk" "$INSTDIR\NidoReplay.exe"
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${Auto} "$(AUTO_HELP)"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  Call un.Clear
  Delete "$INSTDIR\Desinstaller.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\NidoReplay.lnk"
  Delete "$DESKTOP\NidoReplay.lnk"
  DeleteRegValue HKCU "${RUN}" "NidoReplay"
  DeleteRegKey HKCU "${KEY}"
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "$(DATA)" /SD IDNO IDNO keep
    RMDir /r "$LOCALAPPDATA\NidoReplay"
  keep:
SectionEnd
