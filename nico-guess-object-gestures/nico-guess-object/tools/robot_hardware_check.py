"""Local device diagnostics: no position, torque or EEPROM writes."""
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))


def main():
    from nico_game.hardware import DriverMotion
    from nico_game.embodiment import MotionProfile
    from nico_game.vision import CameraSource
    from serial.tools import list_ports
    from pygrabber.dshow_graph import FilterGraph
    report={'status':'running','cameras':FilterGraph().get_input_devices(),
            'ports':[{'port':p.device,'description':p.description,'hwid':p.hwid} for p in list_ports.comports()]}
    destination=ROOT/'artifacts/hardware-check.local.json'
    def save(): destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    save()
    driver=None
    try:
        driver=DriverMotion(MotionProfile(ROOT/'configs/motion.hardware.local.json'))
        report['motors']={'connected':True,'angles':driver.getAngles(driver.getJointNames())}
    except Exception as error:
        report['motors']={'connected':False,'error':str(error)}
    finally:
        if driver:driver.close()
        save()
    report['camera_checks']=[]
    for index,name in enumerate(report['cameras']):
        if 'See3CAM' not in name:continue
        for api in ('dshow','msmf'):
            result={'index':index,'name':name,'backend':api,'frame':False}
            camera=None
            try:
                camera=CameraSource(index,640,480,api)
                deadline=time.monotonic()+9
                while time.monotonic()<deadline:
                    frame=camera.read()
                    if frame is not None:
                        result.update(frame=True,shape=list(frame.image.shape))
                        break
                    time.sleep(.1)
                if not result['frame']:result['error']='No frame within 9 seconds'
            except Exception as error:result['error']=str(error)
            finally:
                if camera:camera.stop()
            report['camera_checks'].append(result)
            save()
    report['status']='complete';save()
    if '--show' in sys.argv:
        from tkinter import Tk, messagebox
        window=Tk();window.withdraw()
        cameras=sum(1 for check in report['camera_checks'] if check['frame'])
        motors=report['motors']['connected']
        text=('Motor feedback: '+('connected' if motors else report['motors'].get('error','failed'))+
              '\nSuccessful camera checks: '+str(cameras)+
              '\n\nStart the game with START-ROBOT-NICO.vbs.\nReport: '+str(destination))
        if motors and cameras: messagebox.showinfo('NICO hardware check',text,parent=window)
        else: messagebox.showerror('NICO hardware check',text,parent=window)
        window.destroy()
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except Exception:
        import traceback
        (ROOT/'artifacts/hardware-check-error.local.txt').write_text(traceback.format_exc())
        raise
