@echo off
chcp 65001 >nul
echo ===================================================
echo   DONG BO CODE VAS & VN-EQUITY LEN STREAMLIT CLOUD
echo ===================================================
set "DST=C:\Users\Le Minh Vu\Desktop\VN-Financial-Suite-Cloud"

echo [1/3] Dang sao chep du lieu moi nhat tu Desktop...
robocopy "C:\Users\Le Minh Vu\Desktop\VAS-Forensic-Risk" "%DST%\VAS-Forensic-Risk" /MIR /XD .venv __pycache__ .git bctc_pdf /XF *.pyc *.pyo *.pdf .env >nul
robocopy "C:\Users\Le Minh Vu\Desktop\VN-Equity-Valuation" "%DST%\VN-Equity-Valuation" /MIR /XD .venv __pycache__ .git /XF *.pyc *.pyo *.pdf .env >nul

echo [2/3] Dang kiem tra thay doi Git...
cd /d "%DST%"
git add .
git diff --cached --quiet
if %errorlevel%==0 (
    echo Khong co thay doi moi nao de cap nhat.
    pause
    exit /b 0
)

echo [3/3] Dang day ban cap nhat len GitHub (Cloud se tu dong cap nhat)...
git commit -m "Cap nhat du lieu va code len Streamlit Cloud"
git push origin main

echo.
echo HOAN TAT! Ca 2 web tren Streamlit Cloud se tu dong cap nhat sau ~30 giay.
pause
