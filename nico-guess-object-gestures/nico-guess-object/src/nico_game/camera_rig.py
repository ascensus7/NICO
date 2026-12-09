"""Two independent capture channels with one shared recognition pipeline."""
import threading
from .sensors import SensorHub, camera_source


class CameraRig:
    def __init__(self, config, catalog, mode, post):
        secondary = dict(config,camera=config.get('camera_secondary','auto'),
                         camera_order=config.get('camera_secondary_order',1))
        # If primary is explicitly set to the second eye, auto chooses the other eye.
        try:
            primary_source = camera_source(config,mode)
            secondary_source = camera_source(secondary,'nico')
            if primary_source == secondary_source and str(secondary['camera'])=='auto':
                alternate = dict(secondary,camera_order=0 if secondary['camera_order']!=0 else 1)
                source = camera_source(alternate,'nico')
                if source != primary_source:
                    secondary['camera_order'] = alternate['camera_order']
        except (RuntimeError,ValueError):
            pass  # Each capture channel reports its own device error without hiding the other.
        def second_post(event):
            if event[0]=='sensor_error' and event[1]=='camera_error':
                post(('sensor_error','camera_secondary_error',event[2]))
            elif event[0]=='camera_timing':
                post(('camera_secondary_timing',*event[1:]))
            else:
                post(event)
        self.primary = SensorHub(config,catalog,mode,post)
        # Never substitute the laptop camera when the second NICO eye is absent.
        self.secondary = SensorHub(secondary,catalog,'nico' if str(secondary['camera'])=='auto' else mode,second_post)
        self.secondary.stop_event = self.primary.stop_event
        self.primary.channels = (self.primary,self.secondary)

    def __getattr__(self, name):
        return getattr(self.primary,name)

    def start(self):
        self.primary.start()
        thread = threading.Thread(target=self.secondary.capture,name='capture-second-eye',daemon=True)
        self.secondary.threads.append(thread)
        thread.start()

    def snapshot(self):
        cameras = (self.primary.snapshot(),self.secondary.snapshot())
        # Compatibility/focus follows an eye which currently sees the player.
        focus = next((row for row in cameras if row['people']),None)
        base = dict(next((row for row in cameras if row['frame'] is not None),cameras[0]))
        if focus is not None:
            base['people'],base['people_frame'] = focus['people'],focus['people_frame']
        base.update(cameras=cameras,generation=tuple(row['generation'] for row in cameras),
                    detector=self.primary.detector_status)
        return base

    def reconnect(self, source=None):
        self.primary.reconnect(source)
        self.secondary.reconnect()

    def disconnect(self):
        self.primary.disconnect()
        self.secondary.disconnect()

    def reset_objects(self):
        # Invalidate in-flight inference so pre-reset detections cannot be reinserted.
        for channel in (self.primary,self.secondary):
            with channel.lock:
                channel.generation += 1
                channel.frame = channel.people_frame = None
                channel.people = ()
                channel.tracker.clear()
                channel.extended_references.clear()

    def stop(self):
        self.primary.stop()
        self.secondary.stop()


def make_sensor_hub(config,catalog,mode,post):
    if config.get('camera_secondary') not in (None,'','off'):
        if str(config.get('camera')) != 'auto' and str(config['camera_secondary']) == str(config.get('camera')):
            raise ValueError('Choose two different camera sources')
        return CameraRig(config,catalog,mode,post)
    return SensorHub(config,catalog,mode,post)
