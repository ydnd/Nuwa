Unicode true
RequestExecutionLevel user
ManifestDPIAware true
CRCCheck force
SetCompressor /FINAL zlib
SetDatablockOptimize on
Name "女娲 (Nuwa)"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\Nuwa"
VIProductVersion "${NUMERIC}"
VIAddVersionKey "ProductName" "女娲 (Nuwa)"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "女娲 · Nuwa Windows x64 Setup"
VIAddVersionKey "LegalCopyright" "Nuwa contributors"
BrandingText "Nuwa  ${VERSION}   |   Windows x64"
ShowInstDetails nevershow
ShowUninstDetails nevershow

!include "MUI2.nsh"
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Nuwa"
!define APP "女娲.exe"
!define MUI_ICON "${ICO}"
!define MUI_UNICON "${ICO}"
!define MUI_ABORTWARNING
!define MUI_UNABORTWARNING

Page custom StartPage StartLeave
!insertmacro MUI_PAGE_INSTFILES
Page custom DonePage DoneLeave
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "Japanese"
!insertmacro MUI_LANGUAGE "Russian"
!insertmacro MUI_LANGUAGE "Korean"

!macro Localize Id EN ZH JA RU KO
  LangString ${Id} ${LANG_ENGLISH} "${EN}"
  LangString ${Id} ${LANG_SIMPCHINESE} "${ZH}"
  LangString ${Id} ${LANG_JAPANESE} "${JA}"
  LangString ${Id} ${LANG_RUSSIAN} "${RU}"
  LangString ${Id} ${LANG_KOREAN} "${KO}"
!macroend
!insertmacro Localize StartTitle "Install Nuwa" "安装女娲" "女娲 をインストール" "Установка Nuwa" "女娲 설치"
!insertmacro Localize StartSub "Convert PDFs and photos to Word on your PC." "在本机把 PDF 和照片转成 Word" "PDF と写真をこの PC で Word に変換" "Локальная конвертация PDF и фото в Word" "이 PC에서 PDF와 사진을 Word로 변환"
!insertmacro Localize Langs "Includes offline OCR for Chinese, English, Japanese, Russian and Korean." "已包含中文、英文、日文、俄文和韩文离线识别模型。" "中国語、英語、日本語、ロシア語、韓国語のオフライン OCR が含まれます。" "Автономное распознавание на китайском, английском, японском, русском и корейском." "중국어, 영어, 일본어, 러시아어, 한국어 오프라인 문자 인식이 포함되어 있습니다."
!insertmacro Localize CurrentUser "Installation folder for this account" "仅为当前用户安装到" "このユーザーのインストール先" "Папка установки для текущего пользователя" "현재 사용자의 설치 폴더"
!insertmacro Localize Desktop "Create a desktop shortcut" "创建桌面快捷方式" "デスクトップにショートカットを作成" "Создать ярлык на рабочем столе" "바탕 화면에 바로 가기 만들기"
!insertmacro Localize Launch "Open Nuwa" "启动女娲" "女娲 を起動" "Запустить Nuwa" "女娲 실행"
!insertmacro Localize DoneTitle "Nuwa is ready" "女娲已安装" "インストールが完了しました" "Nuwa установлена" "설치를 완료했습니다"
!insertmacro Localize DoneSub "Open Nuwa from the Start menu." "可随时从开始菜单打开女娲" "スタートメニューから起動できます" "Запуск из меню «Пуск»" "시작 메뉴에서 열 수 있습니다"
!insertmacro Localize Tip "Drop a PDF, JPG or PNG into the window. Your Word file will be saved beside the original by default." "把 PDF、JPG 或 PNG 拖入窗口即可开始。Word 文档默认保存在原文件旁边。" "PDF、JPG、PNG をウィンドウにドラッグします。Word は既定で元ファイルと同じフォルダーに保存されます。" "Перетащите PDF, JPG или PNG в окно. По умолчанию документ Word сохраняется рядом с оригиналом." "PDF, JPG 또는 PNG를 창에 끌어다 놓으세요. Word 문서는 기본적으로 원본과 같은 폴더에 저장됩니다."
!insertmacro Localize Requirement "Requires Windows 10 or 11 x64 and .NET Framework 4.8." "需要 64 位 Windows 10 或 11 及 .NET Framework 4.8。" "Windows 10 または 11 x64 と .NET Framework 4.8 が必要です。" "Требуется Windows 10 или 11 x64 и .NET Framework 4.8." "Windows 10 또는 11 x64 및 .NET Framework 4.8이 필요합니다."
!insertmacro Localize Busy "Close Nuwa and try again." "请先关闭女娲，等待转换结束后再试。" "女娲 を終了してから再試行してください。" "Закройте Nuwa и повторите попытку." "女娲를 닫고 다시 시도하세요."
!insertmacro Localize OldRuntime "Uninstall the older Nuwa beta in Windows Settings first. Your documents will remain." "请先在 Windows 设置中卸载旧版女娲，再运行安装程序。原件和成稿会保留。" "Windows の設定で旧ベータ版をアンインストールしてから再実行してください。文書は保持されます。" "Сначала удалите предыдущую бета-версию через настройки Windows. Документы сохранятся." "Windows 설정에서 이전 베타 버전을 먼저 제거하세요. 문서는 유지됩니다."
!insertmacro Localize Occupied "Installation folder is already in use. No files changed." "安装目录已有其他内容，未修改任何文件。" "インストール先は使用中です。変更はありません。" "Папка установки занята. Файлы не изменены." "설치 폴더가 이미 사용 중입니다. 파일은 변경되지 않았습니다."
!insertmacro Localize Space "Free up 1 GB on the installation drive and try again." "请在安装盘预留至少 1 GB 可用空间后重试。" "1 GB 以上の空き容量を確保してください。" "Освободите не менее 1 ГБ места на диске." "설치 드라이브에 1GB 이상 여유 공간이 필요합니다."
!insertmacro Localize Repair "Install again to repair the application." "安装未完成，请重新运行安装程序修复。" "再度インストールしてください。" "Повторите установку для восстановления файлов." "다시 설치하여 복구하세요."

Var Shortcut
Var OpenApp
Var Box
Var Dialog
Var IconHandle
Var Owned

!macro Guard msg
  MessageBox MB_ICONSTOP|MB_OK "$(${msg})" /SD IDOK
  SetErrorLevel 1
  Abort
!macroend

!macro RequireClosed filename
  ${If} ${FileExists} "$INSTDIR\${filename}"
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\${filename}",i 0x40000000,i 0,p 0,i 3,i 0,p 0)p.r0'
  ${If} $0 == -1
    !insertmacro Guard Busy
  ${EndIf}
  System::Call 'kernel32::CloseHandle(p r0)'
  ${EndIf}
!macroend

!macro CheckRunning
  !insertmacro RequireClosed "${APP}"
  !insertmacro RequireClosed "PaperWordUI.dll"
  !insertmacro RequireClosed "PaperWordEngine\PaperWordEngine.exe"
!macroend

Function .onInit
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Nuwa"
  StrCpy $Shortcut 1
  StrCpy $OpenApp 0
  ${IfNot} ${AtLeastWin10}
  ${OrIfNot} ${IsNativeAMD64}
    !insertmacro Guard Requirement
  ${EndIf}
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full" "Release"
  ${If} $0 < 528040
    !insertmacro Guard Requirement
  ${EndIf}
  ReadRegStr $Owned HKCU "${KEY}" "InstallLocation"
  ${If} $Owned != "$INSTDIR"
    ${If} ${FileExists} "$INSTDIR\*.*"
    ${OrIf} $Owned != ""
      !insertmacro Guard Occupied
    ${EndIf}
  ${EndIf}
  ; Leave cleanup of the previous package to its own uninstaller.
  ${If} ${FileExists} "$INSTDIR\PaperWordEngine\_internal\onnxruntime\capi\DirectML.dll"
  ${OrIf} ${FileExists} "$INSTDIR\PaperWordEngine\_internal\cv2\opencv_videoio_ffmpeg4110_64.dll"
    !insertmacro Guard OldRuntime
  ${EndIf}
  ${GetRoot} "$INSTDIR" $1
  ${DriveSpace} "$1\" "/D=F /S=M" $0
  ${If} $0 < 1024
    !insertmacro Guard Space
  ${EndIf}
  !insertmacro CheckRunning
FunctionEnd

Function un.onInit
  SetShellVarContext current
  SetRegView 64
  ReadRegStr $Owned HKCU "${KEY}" "InstallLocation"
  ${If} $Owned != "$LOCALAPPDATA\Programs\Nuwa"
  ${OrIf} $INSTDIR != $Owned
    !insertmacro Guard Occupied
  ${EndIf}
  !insertmacro CheckRunning
FunctionEnd

!macro Body title subtitle paragraph
  !insertmacro MUI_HEADER_TEXT "$(${title})" "$(${subtitle})"
  nsDialogs::Create 1018
  Pop $Dialog
  ${If} $Dialog == error
    Abort
  ${EndIf}
  ${NSD_CreateIcon} 1u 8u 26u 28u ""
  Pop $0
  ${NSD_SetIconFromInstaller} $0 $IconHandle
  ${NSD_CreateLabel} 34u 7u 262u 34u "$(${paragraph})"
  Pop $0
!macroend

Function StartPage
  !insertmacro Body StartTitle StartSub Langs
  ${NSD_CreateLabel} 1u 49u 296u 12u "$(CurrentUser)"
  Pop $0
  ${NSD_CreateLabel} 1u 65u 296u 27u "$INSTDIR"
  Pop $0
  ${NSD_CreateCheckbox} 1u 106u 296u 18u "$(Desktop)"
  Pop $Box
  ${NSD_SetState} $Box $Shortcut
  nsDialogs::Show
  ${NSD_FreeIcon} $IconHandle
FunctionEnd

Function StartLeave
  ${NSD_GetState} $Box $Shortcut
FunctionEnd

Function DonePage
  !insertmacro Body DoneTitle DoneSub Tip
  ${NSD_CreateCheckbox} 1u 58u 296u 18u "$(Launch)"
  Pop $Box
  ${NSD_Check} $Box
  nsDialogs::Show
  ${NSD_FreeIcon} $IconHandle
FunctionEnd

Function DoneLeave
  ${NSD_GetState} $Box $OpenApp
FunctionEnd

Function .onInstSuccess
  ${If} $OpenApp == 1
    SetOutPath "$INSTDIR"
    Exec '"$INSTDIR\${APP}"'
  ${EndIf}
FunctionEnd

; Never replace a pre-existing shortcut or remove one the user has since changed.
!macro CreateLink place
  ${IfNot} ${FileExists} "${place}\女娲.lnk"
    ClearErrors
    CreateShortCut "${place}\女娲.lnk" "$INSTDIR\${APP}" "" "$INSTDIR\${APP}" 0
    ${IfNot} ${Errors}
      GetFileTime "${place}\女娲.lnk" $1 $2
      WriteRegStr HKCU "${KEY}" "${place}\LinkTime" "$1-$2"
    ${EndIf}
  ${EndIf}
!macroend
!macro RemoveLink place
  ${If} ${FileExists} "${place}\女娲.lnk"
    ReadRegStr $0 HKCU "${KEY}" "${place}\LinkTime"
    GetFileTime "${place}\女娲.lnk" $1 $2
    ${If} $0 == "$1-$2"
      Delete "${place}\女娲.lnk"
    ${EndIf}
  ${EndIf}
!macroend

Section "Nuwa"
  SetAutoClose true
  SetOverwrite on
  SetOutPath "$INSTDIR"
  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "女娲 (Nuwa)"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${APP},0"
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${SIZE}
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  ${If} ${Errors}
    !insertmacro Guard Repair
  ${EndIf}
  !include "${WORK}\install.nsh"
  SetOutPath "$INSTDIR"
  !insertmacro CreateLink "$SMPROGRAMS"
  ${If} $Shortcut == 1
    !insertmacro CreateLink "$DESKTOP"
  ${Else}
    !insertmacro RemoveLink "$DESKTOP"
  ${EndIf}
SectionEnd

Section "Uninstall"
  !insertmacro RemoveLink "$DESKTOP"
  !insertmacro RemoveLink "$SMPROGRAMS"
  SetOutPath "$LOCALAPPDATA"
  !include "${WORK}\remove.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  DeleteRegKey HKCU "${KEY}"
  RMDir "$INSTDIR"
SectionEnd
