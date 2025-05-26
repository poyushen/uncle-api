xcopy . C:\tour-manager\ /E /I /Y
cd C:\tour-manager\
xcopy ".\run.vbs" "%USERPROFILE%\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup" /Y
pip3 install -r requirements.txt
