"""Install a per-user Windows logon launcher without elevation."""
from pathlib import Path
import win32com.client
from background import ROOT, PYTHON, launch

NAME = "Aircon Tracker Health"
SCRIPT = ROOT/"background.py"


def scheduled():
    service=win32com.client.Dispatch("Schedule.Service")
    service.Connect()
    folder=service.GetFolder("\\")
    task=service.NewTask(0)
    task.RegistrationInfo.Description="Start Aircon Tracker at sign-in and check it every 30 minutes."
    network=win32com.client.Dispatch("WScript.Network")
    user=network.UserDomain+"\\"+network.UserName
    task.Principal.UserId=user
    task.Principal.LogonType=3  # interactive token
    task.Principal.RunLevel=0
    settings=task.Settings
    settings.DisallowStartIfOnBatteries=False
    settings.StopIfGoingOnBatteries=False
    settings.StartWhenAvailable=True
    settings.MultipleInstances=2
    settings.ExecutionTimeLimit="PT0S"
    trigger=task.Triggers.Create(9)  # logon
    trigger.UserId=user
    # One recurring clock trigger also covers the installation session.
    from datetime import datetime,timedelta
    once=task.Triggers.Create(1)
    once.StartBoundary=(datetime.now()+timedelta(minutes=30)).isoformat(timespec="seconds")
    once.Repetition.Interval="PT30M"
    action=task.Actions.Create(0)
    action.Path=str(PYTHON)
    action.Arguments=f'"{SCRIPT}" --watch'
    action.WorkingDirectory=str(ROOT)
    registered=folder.RegisterTaskDefinition(NAME,task,6,user,"",3)
    registered.Run("")
    print("Installed and started:",registered.Path)


def startup():
    from win32com.shell import shell,shellcon
    folder=Path(shell.SHGetFolderPath(0,shellcon.CSIDL_STARTUP,None,0))
    path=folder/(NAME+".lnk")
    link=win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
    link.TargetPath=str(PYTHON)
    link.Arguments=f'"{SCRIPT}" --watch'
    link.WorkingDirectory=str(ROOT)
    link.Description="Start Aircon Tracker and check it every 30 minutes"
    link.Save()
    if not path.is_file():
        raise OSError("Startup shortcut missing")
    launch("background.py","--watch")
    print("Installed and started:",path)


if __name__=="__main__":
    try:
        scheduled()
    except Exception as exc:
        print("Scheduler unavailable:",type(exc).__name__)
        startup()
