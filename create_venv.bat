@echo off
chcp 65001 >nul

REM === 设置虚拟环境目录名 ===
set VENV_NAME=venv

REM === 检查 Python 是否可用 ===
python --version >nul 2>&1
if errorlevel 1 (
echo 未检测到 Python，请先安装 Python 并加入 PATH
pause
exit /b
)

REM === 判断虚拟环境是否已存在 ===
if exist %VENV_NAME%\Scripts\activate.bat (
echo 检测到已有虚拟环境: %VENV_NAME%
) else (
echo 未检测到虚拟环境，正在创建...
python -m venv %VENV_NAME%

if not exist %VENV_NAME%\Scripts\activate.bat (
    echo 虚拟环境创建失败
    pause
    exit /b
)
echo 虚拟环境创建成功！

)

echo 正在激活虚拟环境...
call %VENV_NAME%\Scripts\activate.bat

echo.
echo 当前环境: %VENV_NAME%
echo.

cmd /k
