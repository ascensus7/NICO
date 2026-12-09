"""Autonomous robot game. All Tk calls stay on the GUI thread; hardware never does."""
import json
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
from .autonomy import InteractionPolicy,intent,voice_answer
from .catalog import normalize
from .embodiment import RobotController
from .engine import RoundEngine,State
from .i18n import tr
from .listening import OfflineListener, VOICE_ANSWER_TIMEOUT, VOICE_STARTUP_TIMEOUT, microphone_selection
from .paths import ROOT
from .scene import SceneSnapshot
from .session import GameSession,ROUND_BREAK_SECONDS,RULES
from .object_memory import ObjectMemory
from .vision import Frame
from .speech import SpeechOutput, audio_device_name, list_audio_devices
from .skeleton import SkeletonView,SkeletonModel
from .ui import EventLog


class RobotApplication:
    def __init__(self,window,catalog,config,args,start_services=True,hub=None,controller=None):
        self.window,self.catalog,self.config,self.args = window,catalog,config,args
        self.language = config.get("language","sk")
        status_file=ROOT/"catalog/runtime_status.json"
        self.runtime_status=json.loads(status_file.read_text(encoding="utf-8")) if status_file.is_file() else {}
        self.memory=ObjectMemory(catalog, ROOT/"data/object_memory.local.json" if start_services else None)
        self.engine = RoundEngine(catalog,self.language)
        self.policy = InteractionPolicy(cooldown=config.get("invite_cooldown",60))
        self.log = EventLog()
        self.events = queue.SimpleQueue()
        self.closed = False
        self.started_at=time.monotonic()
        self.phase = "observe"
        self.session = None
        self.round_snapshot = None
        self.selected_id = None
        self.study_deadline = None
        self.advance_at = None
        self.target_missing_since = None
        self.pause_reason = None
        self.pause_remaining = None
        self.dialog_remaining = None
        self.want_start = False
        self.awake_until = 0
        self.last_dialog = 0
        self.dialog_message = None
        self.speech_kind = None
        self.speech_epoch = 0
        self.speaking = False
        self.listen_after = 0
        self.listener = None
        self.listener_ready = False
        self.listener_start_id = None
        self.voice_deadline = None
        self.voice_round_remaining = None
        self.microphone_test = None
        self.microphone_test_deadline = None
        self.sensor = hub
        self.scene = {"frame":None,"detections":(),"people":(),"status":"camera_opening","detector":"model_loading","dark":False,"seconds":None,"generation":0}
        self.last_generation = None
        self.last_table = None
        self.last_render = 0
        self.status_key = "observing"
        self.error_keys = set()
        self.error_details = {}
        self.speech = SpeechOutput(self.language,not args.no_audio,timeout=60)
        self.robot = controller
        self.static = []
        self.build()
        if self.robot is None:
            try:
                self.robot = RobotController(getattr(args,"robot_profile",None) or config.get("motor_profile"),
                                            config.get("led_port"),self.post)
            except Exception as error:
                self.robot = RobotController(post=self.post)
                self.report_error("robot_error",error)
        self.translate()
        window.report_callback_exception=self.callback_error
        self.bridge = None
        if getattr(args,"thriss_root",None):
            try:
                from .thriss import ThrissBridge
                self.bridge = ThrissBridge(args.thriss_root)
            except Exception as error:
                self.report_error("bridge_error",error)
        if start_services:
            self.start_services()
        window.protocol("WM_DELETE_WINDOW",self.close)
        window.bind("<Escape>",lambda event:self.stop_robot())
        window.bind("<Return>",lambda event:self.answer() if self.phase=="game" else None)
        self.poll_id = window.after(40,self.poll)

    def t(self,key,**values):
        return tr(self.language,key,**values)

    def label(self,parent,key,**options):
        widget = ttk.Label(parent,text=self.t(key),**options)
        self.static.append((widget,key)); return widget

    def button(self,parent,key,command,**options):
        widget = ttk.Button(parent,text=self.t(key),command=command,**options)
        self.static.append((widget,key)); return widget

    def build(self):
        root = self.window
        root.title(self.t("title"))
        width,height=min(1320,root.winfo_screenwidth()-40),min(760,root.winfo_screenheight()-110)
        root.geometry(f"{width}x{height}")
        root.minsize(min(1000,width),min(620,height))
        ttk.Style(root).configure("TButton",padding=(7,5))
        top = ttk.Frame(root,padding=10); top.pack(fill="x")
        self.label(top,"title",font=("Segoe UI",18,"bold")).pack(side="left")
        self.language_var = tk.StringVar(value=self.language)
        for code,text in (("sk","Slovenčina"),("en","English")):
            ttk.Radiobutton(top,text=text,variable=self.language_var,value=code,command=self.change_language).pack(side="left",padx=7)
        self.button(top,"stop_robot",self.stop_robot).pack(side="right",padx=5)
        self.button(top,"stop",self.close).pack(side="right",padx=5)
        self.audio_var = tk.BooleanVar(value=not self.args.no_audio)
        audio = ttk.Checkbutton(top,variable=self.audio_var,command=self.toggle_audio)
        self.static.append((audio,"audio")); audio.pack(side="right")
        self.status = tk.StringVar()
        ttk.Label(root,textvariable=self.status,font=("Segoe UI",12,"bold"),padding=(12,5),wraplength=1250).pack(fill="x")
        self.errors = tk.StringVar()
        ttk.Label(root,textvariable=self.errors,foreground="#9b2437",wraplength=1250,padding=(12,2)).pack(fill="x")
        body = ttk.Frame(root,padding=(10,3)); body.pack(fill="both",expand=True)
        body.columnconfigure(0,weight=1); body.columnconfigure(1,minsize=280); body.rowconfigure(0,weight=1)
        self.tabs = ttk.Notebook(body); self.tabs.grid(row=0,column=0,sticky="nsew",padx=(0,10))
        self.play_tab,self.settings_tab = ttk.Frame(self.tabs,padding=8),ttk.Frame(self.tabs,padding=10)
        self.tabs.add(self.play_tab,text=self.t("game")); self.tabs.add(self.settings_tab,text=self.t("robot_settings"))
        right = ttk.Frame(body); right.grid(row=0,column=1,sticky="nsew")
        self.label(right,"robot_skeleton",font=("Segoe UI",13,"bold")).pack(pady=6)
        self.robot_status = tk.StringVar()
        ttk.Label(right,textvariable=self.robot_status,wraplength=265).pack(fill="x",pady=5)
        self.skeleton_canvas = tk.Canvas(right,width=280,height=360,bg="#132632",highlightthickness=0)
        self.skeleton_canvas.pack(fill="both",expand=True)
        self.skeleton = SkeletonView(self.skeleton_canvas)
        self.label(right,"skeleton_help",wraplength=265).pack(pady=6)
        self.button(right,"resume",self.resume).pack(pady=4)
        self.views = {key:ttk.Frame(self.play_tab) for key in ("observe","study","game","summary")}
        self.play_tab.rowconfigure(0,weight=1)
        self.play_tab.columnconfigure(0,weight=3,uniform="game_columns")
        self.play_tab.columnconfigure(1,weight=2,uniform="game_columns")
        observe = self.views["observe"]
        observe.columnconfigure(0,weight=2); observe.columnconfigure(1,weight=1); observe.rowconfigure(1,weight=1)
        self.label(observe,"autonomy_help",wraplength=780).grid(row=0,column=0,columnspan=2,sticky="ew",pady=5)
        camera_pair = ttk.Frame(self.play_tab)
        camera_pair.grid(row=0,column=0,sticky="nsew",padx=(0,8))
        camera_pair.rowconfigure(1,weight=1)
        self.camera_canvases = []
        self.camera_transforms = {}
        self.secondary_zoom = tk.BooleanVar(value=False)
        for eye in range(2):
            camera_pair.columnconfigure(eye,weight=1,uniform="eyes")
            toolbar = ttk.Frame(camera_pair)
            toolbar.grid(row=0, column=eye, pady=4)
            self.label(toolbar, "camera_primary" if eye == 0 else "camera_secondary").pack(side="left")
            if eye == 1:
                zoom = ttk.Checkbutton(toolbar, variable=self.secondary_zoom)
                self.static.append((zoom, "camera_zoom"))
                zoom.pack(side="left", padx=(8, 0))
            canvas = tk.Canvas(camera_pair,bg="#172d3b",width=260,height=260,highlightthickness=0)
            canvas.grid(row=1,column=eye,sticky="nsew",padx=3)
            canvas.bind("<Button-1>",lambda event,index=eye:self.click_box(event,index))
            self.camera_canvases.append(canvas)
        self.camera_canvas = self.camera_canvases[0]
        side = ttk.Frame(observe); side.grid(row=1,column=0,columnspan=2,sticky="nsew")
        self.tree = ttk.Treeview(side,columns=("name","evidence"),show="headings",selectmode="browse",height=8)
        self.tree.column("name",width=190); self.tree.pack(fill="both",expand=True)
        self.tree.column("evidence",width=100)
        self.tree.bind("<<TreeviewSelect>>",self.choose_row)
        self.selection_text = tk.StringVar()
        ttk.Label(side,textvariable=self.selection_text,wraplength=200).pack(pady=5)
        self.camera_info = tk.StringVar()
        ttk.Label(observe,textvariable=self.camera_info,wraplength=780).grid(row=2,column=0,columnspan=2,sticky="ew",pady=7)
        self.label(observe,"live_help",wraplength=780).grid(row=3,column=0,columnspan=2,sticky="ew",pady=5)
        memory_actions = ttk.Frame(side)
        memory_actions.pack(fill="x",pady=(0,6),before=self.tree)
        self.start_button = self.button(memory_actions,"start_series",self.start_game)
        self.start_button.pack(fill="x",padx=4,pady=2)
        self.reset_memory_button = self.button(camera_pair,"reset_objects",self.reset_objects)
        self.reset_memory_button.grid(row=2,column=0,columnspan=2,padx=4,pady=6)
        study = self.views["study"]
        self.study_text = tk.StringVar()
        ttk.Label(study,textvariable=self.study_text,font=("Segoe UI",15,"bold")).pack(pady=8)
        self.study_canvas = tk.Canvas(study,bg="#172d3b",width=600,height=360,highlightthickness=0)
        self.study_canvas.pack(fill="both",expand=True)
        self.button(study,"abort",self.end_series).pack(pady=8)
        game = self.views["game"]
        bottom = ttk.Frame(game); bottom.pack(side="bottom",fill="x",pady=8)
        for index,(key,command) in enumerate([("repeat",lambda:self.answer("repeat")),("next_hint",lambda:self.answer("next")),
                            ("give_up",lambda:self.answer("give up")),("abort",self.end_series)]):
            bottom.columnconfigure(index%2,weight=1)
            self.button(bottom,key,command).grid(row=index//2,column=index%2,sticky="ew",padx=3,pady=2)
        self.round_text = tk.StringVar()
        ttk.Label(game,textvariable=self.round_text,font=("Segoe UI",14,"bold"),wraplength=360).pack(pady=10)
        self.clue = tk.StringVar()
        self.clue_label = tk.Label(game,textvariable=self.clue,wraplength=800,font=("Segoe UI",17),
                                 bg="#eaf3f8",fg="#16394e",padx=14,pady=18,justify="left")
        self.clue_label.pack(fill="x",pady=10)
        game.bind("<Configure>",lambda e:self.clue_label.configure(wraplength=max(250,e.width-35)))
        self.attempts_text,self.timer_text,self.feedback = tk.StringVar(),tk.StringVar(),tk.StringVar()
        ttk.Label(game,textvariable=self.attempts_text).pack(pady=5)
        ttk.Label(game,textvariable=self.timer_text,font=("Segoe UI",14,"bold")).pack(pady=5)
        self.timer = ttk.Progressbar(game,maximum=100); self.timer.pack(fill="x",padx=25,pady=5)
        self.label(game,"voice_answer_help",wraplength=760).pack(pady=8)
        answer_line = ttk.Frame(game); answer_line.pack(fill="x",pady=8)
        self.answer_entry = ttk.Entry(answer_line,font=("Segoe UI",16))
        self.answer_entry.pack(side="left",fill="x",expand=True,padx=5)
        self.answer_button = self.button(answer_line,"answer",self.answer); self.answer_button.pack(side="left",padx=5)
        self.voice_button = None
        if not getattr(self.args,"no_listen",False):
            self.voice_button = self.button(answer_line,"voice_input",self.voice)
            self.voice_button.pack(side="left",padx=5)
        ttk.Label(game,textvariable=self.feedback,wraplength=760,font=("Segoe UI",12,"bold")).pack(pady=10)
        summary = self.views["summary"]
        self.summary_text = tk.StringVar()
        ttk.Label(summary,textvariable=self.summary_text,font=("Segoe UI",18,"bold")).pack(pady=15)
        self.summary_table = ttk.Treeview(summary,columns=("object","result","points"),show="headings",height=9)
        for column in ("object","result","points"):
            self.summary_table.column(column,width=160,anchor="center")
        self.summary_table.pack(fill="both",expand=True,pady=10)
        self.button(summary,"again",self.observe).pack(pady=10)
        self.build_settings()
        self.show("observe")

    def build_settings(self):
        canvas=tk.Canvas(self.settings_tab,highlightthickness=0)
        scrollbar=ttk.Scrollbar(self.settings_tab,orient="vertical",command=canvas.yview)
        scrollbar.pack(side="right",fill="y");canvas.pack(side="left",fill="both",expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        page=ttk.Frame(canvas)
        item=canvas.create_window(0,0,anchor="nw",window=page)
        page.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(item,width=e.width))
        page.columnconfigure(1,weight=1)
        self.setting_vars = {}
        self.audio_boxes = {}
        self.audio_default = self.t("system_audio")
        self.microphone_status = tk.StringVar()
        microphone = microphone_selection(self.config.get("microphone"))
        fields = [("camera","camera",str(self.config.get("camera","auto"))),
                  ("camera_secondary","camera_secondary_source",str(self.config.get("camera_secondary","auto"))),
                  ("microphone","microphone",str(microphone) if microphone is not None else ""),
                  ("led_port","led_port",self.config.get("led_port") or ""),
                  ("motor_profile","motor_profile",str(getattr(self.args,"robot_profile",None) or self.config.get("motor_profile") or "")),
                  ("speaker","speaker",self.config.get("speaker") or "")]
        for row,(key,label,value) in enumerate(fields):
            self.label(page,label,wraplength=200).grid(row=row,column=0,sticky="w",pady=7,padx=5)
            var = tk.StringVar(value=value); self.setting_vars[key] = var
            if key in ("microphone", "speaker"):
                var.set(audio_device_name(value) or self.audio_default)
                field = ttk.Combobox(page,textvariable=var,state="readonly",postcommand=self.refresh_audio_devices)
                field.configure(values=(self.audio_default,))
                self.audio_boxes[key] = field
            else:
                field = ttk.Entry(page,textvariable=var)
            field.grid(row=row,column=1,sticky="ew",padx=5)
        self.invite_var = tk.BooleanVar(value=self.config.get("auto_invite",True))
        self.listen_var = tk.BooleanVar(value=self.config.get("microphone_enabled",True) and not getattr(self.args,"no_listen",False))
        self.extended_var = tk.BooleanVar(value=self.config.get("extended_detection",True))
        for row,key,var in [(6,"auto_invite",self.invite_var),(7,"microphone_enabled",self.listen_var),(8,"extended_detection",self.extended_var)]:
            widget = ttk.Checkbutton(page,variable=var); self.static.append((widget,key))
            widget.grid(row=row,column=0,columnspan=2,sticky="w",pady=6)
        self.difficulty_var = tk.StringVar(value=self.config.get("difficulty","normal"))
        self.label(page,"difficulty").grid(row=9,column=0,sticky="w",pady=8)
        radios = ttk.Frame(page); radios.grid(row=9,column=1,sticky="w")
        for level in RULES:
            widget = ttk.Radiobutton(radios,variable=self.difficulty_var,value=level)
            self.static.append((widget,level)); widget.pack(side="left",padx=4)
        self.rounds_var = tk.StringVar(value=str(self.config.get("rounds",5)))
        self.label(page,"rounds").grid(row=10,column=0,sticky="w",pady=8)
        ttk.Combobox(page,values=[1,5,10],textvariable=self.rounds_var,state="readonly",width=7).grid(row=10,column=1,sticky="w")
        self.mode_var = tk.StringVar(value=self.config.get("game_mode","memory"))
        self.label(page,"mode").grid(row=11,column=0,sticky="w",pady=8)
        modes = ttk.Frame(page); modes.grid(row=11,column=1,sticky="w")
        for mode in ("memory","classic"):
            widget = ttk.Radiobutton(modes,variable=self.mode_var,value=mode)
            self.static.append((widget,mode)); widget.pack(side="left",padx=4)
        actions = ttk.Frame(page); actions.grid(row=12,column=0,columnspan=2,pady=12,sticky="ew")
        for column, (key, command) in enumerate((("refresh_audio", self.refresh_audio_devices),
                                                 ("test_microphone", self.test_microphone), ("voice_test", self.test_voice))):
            button = self.button(actions,key,command)
            if key == "test_microphone" and getattr(self.args, "no_listen", False):
                button.state(["disabled"])
            button.grid(row=0,column=column,sticky="w",padx=4)
        ttk.Label(actions,textvariable=self.microphone_status,wraplength=620).grid(row=1,columnspan=3,sticky="w",padx=4,pady=4)
        self.button(actions,"apply_settings",self.apply_settings).grid(row=2,column=0,sticky="w",padx=4)
        self.disconnect_button=self.button(actions,"disconnect",self.disconnect_camera)
        self.disconnect_button.grid(row=2,column=1,sticky="w",padx=4)
        self.label(page,"hardware_help",wraplength=760).grid(row=13,column=0,columnspan=2,sticky="ew",pady=8)
        self.arm_var = tk.BooleanVar(value=False)
        self.arm_check = ttk.Checkbutton(page,variable=self.arm_var,command=self.toggle_arm,state="disabled")
        self.static.append((self.arm_check,"arm_enable"))
        self.arm_check.grid(row=14,column=0,columnspan=2,sticky="w",padx=5)
        self.label(page,"arm_help",wraplength=760).grid(row=15,column=0,columnspan=2,sticky="ew",padx=5,pady=5)
        self.label(page,"motion_test",font=("Segoe UI",12,"bold")).grid(row=16,column=0,columnspan=2,sticky="w",pady=10)
        motion=ttk.Frame(page);motion.grid(row=17,column=0,columnspan=2,sticky="ew",pady=5)
        self.joint_var,self.angle_var=tk.StringVar(value="head_y"),tk.StringVar(value="0")
        self.joint_box=ttk.Combobox(motion,textvariable=self.joint_var,values=["head_y","head_z"],state="readonly",width=18)
        self.label(motion,"joint").pack(side="left",padx=4);self.joint_box.pack(side="left",padx=4)
        self.label(motion,"angle").pack(side="left",padx=4)
        ttk.Entry(motion,textvariable=self.angle_var,width=7).pack(side="left",padx=4)
        self.button(motion,"move_joint",self.move_joint).pack(side="left",padx=4)
        gestures=ttk.Frame(page);gestures.grid(row=18,column=0,columnspan=2,sticky="w",pady=8)
        for label,name in [("greet","greet"),("success_gesture","success"),("idle_gesture","idle")]:
            self.button(gestures,label,lambda n=name:self.test_gesture(n)).pack(side="left",padx=4)
        self.tabs.bind("<<NotebookTabChanged>>", lambda event: self.refresh_audio_devices()
                       if self.tabs.select() == str(self.settings_tab) else None)

    def toggle_arm(self):
        enabled = self.arm_var.get()
        if enabled and self.phase in {"game","study"}:
            self.arm_var.set(self.robot.snapshot()["arm_enabled"])
            self.status_key = "settings_after_game"
            return
        if self.robot.set_arm_enabled(enabled):
            for key in ("arm_error", "arm_partial"):
                self.error_keys.discard(key)
                self.error_details.pop(key, None)
            self.errors.set(self.error_text())
        else:
            self.arm_var.set(self.robot.snapshot()["arm_enabled"])
            self.report_error("arm_error",self.t("motion_rejected"))

    def refresh_audio_devices(self):
        try:
            inputs, outputs = list_audio_devices()
        except Exception as error:
            self.report_error("audio_error",error)
            return
        for key, devices in (("microphone", inputs.values()), ("speaker", outputs)):
            current = self.selected_audio(key)
            if key == "microphone" and isinstance(current, int):
                current = inputs.get(current, str(current))
                self.setting_vars[key].set(current)
            values = list(dict.fromkeys([self.audio_default, *devices]))
            self.audio_boxes[key].configure(values=values)

    def selected_audio(self, key):
        value = self.setting_vars[key].get().strip()
        if value == self.audio_default:
            return None
        return microphone_selection(value) if key == "microphone" else audio_device_name(value) or None

    def test_microphone(self):
        if self.phase in {"study", "game"}:
            self.status_key = "settings_after_game"
            return
        if self.speaking:
            return
        if self.microphone_test is not None:
            self.finish_microphone_test("")
            return
        self.stop_listener()
        try:
            self.microphone_test = OfflineListener(self.config["whisper_model"], self.selected_audio("microphone"))
            self.microphone_test_deadline = time.monotonic() + VOICE_STARTUP_TIMEOUT
            self.microphone_status.set(self.t("voice_loading"))
        except Exception as error:
            self.finish_microphone_test(str(error))

    def finish_microphone_test(self, message):
        if self.microphone_test is not None:
            self.microphone_test.stop()
            self.microphone_test = None
        self.microphone_status.set(message)
        if self.listener_start_id is None and not self.closed and self.config.get("microphone_enabled", True):
            self.listener_start_id = self.window.after(0, self.start_listener)

    def test_voice(self):
        if self.phase in {"study","game"}:
            self.status_key = "settings_after_game"
            return
        if self.microphone_test is not None:
            self.finish_microphone_test("")
        self.speak(self.t("voice_text"),"test")

    def move_joint(self):
        try:
            if self.phase in {"game","study"}:
                self.status_key="settings_after_game";return
            accepted=self.robot.move_pose({self.joint_var.get():float(self.angle_var.get())})
            if not accepted: raise ValueError("Robot is stopped")
        except Exception as error:
            self.report_error("motion_rejected",error)

    def test_gesture(self,name):
        if self.phase in {"game","study"}:
            self.status_key="settings_after_game";return
        if not self.robot.gesture(name, with_arm=True):
            self.report_error("motion_rejected","Gesture not approved or robot stopped")

    def post(self,event):
        if self.closed:
            return
        # Video stays in SensorHub; this queue carries only infrequent control events.
        self.events.put(event)

    def report_error(self,key,error):
        self.error_keys.add(key)
        self.error_details[key] = str(error)
        self.errors.set(self.error_text())
        self.log.write(self.engine,key,error=str(error))

    def error_text(self):
        return " · ".join(self.t(key) + (": " + self.error_details[key] if self.error_details.get(key) else "")
                          for key in sorted(self.error_keys))

    def callback_error(self,kind,error,traceback):
        self.stop_speech()
        self.robot.stop()
        self.policy.paused=True
        self.report_error("application_error",error)

    def start_camera(self):
        from .camera_rig import make_sensor_hub
        if self.sensor is None:
            self.sensor = make_sensor_hub(self.config,self.catalog,self.args.mode,self.post)
        self.sensor.start()

    def start_services(self):
        self.start_camera()
        def skeleton():
            try:
                model = SkeletonModel(self.config["clip_directory"]/"nico_upper_ukba.urdf")
                self.post(("skeleton_ready",model))
            except Exception as error:
                self.post(("sensor_error","skeleton_error",str(error)))
        threading.Thread(target=skeleton,daemon=True).start()
        self.listener_start_id=self.window.after(1200,self.start_listener)

    def stop_listener(self):
        if self.listener_start_id is not None:
            self.window.after_cancel(self.listener_start_id)
            self.listener_start_id = None
        if self.listener:
            self.listener.stop()
            self.listener = None
        self.listener_ready = False

    def start_listener(self):
        self.listener_start_id = None
        if self.listener or self.microphone_test is not None or self.closed or getattr(self.args,"no_listen",False):
            return
        if not self.config.get("microphone_enabled",True) and self.voice_deadline is None:
            return
        try:
            device = self.config.get("microphone")
            self.listener = OfflineListener(self.config["whisper_model"],device)
            self.listener_ready = False
            self.error_keys.discard("voice_error")
        except Exception as error:
            self.cancel_voice_request()
            if self.phase == "game":
                self.feedback.set(self.t("voice_error"))
            self.report_error("voice_error",error)

    def voice(self):
        if (self.voice_button is None or self.voice_deadline is not None
                or self.phase != "game" or self.engine.state != State.WAITING_ANSWER
                or self.policy.paused or self.speaking):
            return
        now = time.monotonic()
        if now < self.listen_after:
            return
        self.voice_deadline = now + (VOICE_ANSWER_TIMEOUT if self.listener_ready else VOICE_STARTUP_TIMEOUT)
        if self.engine.deadline is not None:
            self.voice_round_remaining = max(0, self.engine.deadline - now)
            self.engine.deadline = None
        self.feedback.set(self.t("listening" if self.listener_ready else "voice_loading"))
        if self.listener_start_id is None:
            self.start_listener()

    def cancel_voice_request(self):
        if self.voice_deadline is not None:
            self.voice_deadline = None
            self.feedback.set("")
        if self.voice_round_remaining is not None:
            if self.engine.state == State.WAITING_ANSWER and self.engine.deadline is None:
                self.engine.deadline = time.monotonic() + self.voice_round_remaining
            self.voice_round_remaining = None

    def poll_listener(self, now):
        if self.microphone_test is not None:
            if now >= self.microphone_test_deadline:
                self.finish_microphone_test(self.t("voice_error"))
                return
            for event in self.microphone_test.poll():
                if event[0] == "listener_ready":
                    self.microphone_test_deadline = now + VOICE_ANSWER_TIMEOUT
                    self.microphone_test.set_context("mic_test", self.language, True)
                    self.microphone_status.set(self.t("microphone_prompt"))
                elif event[0] in {"heard", "listener_error"}:
                    message = self.t("microphone_heard", text=event[2]) if event[0] == "heard" else event[1]
                    self.finish_microphone_test(message)
                    break
            return
        if self.voice_deadline is not None and now >= self.voice_deadline:
            self.cancel_voice_request()
            self.feedback.set(self.t("voice_error"))
        if not self.listener:
            return
        automatic = self.config.get("microphone_enabled",True)
        if not automatic and self.voice_deadline is None:
            self.stop_listener()
            return
        answering = self.phase == "game" and self.engine.state == State.WAITING_ANSWER and not self.policy.paused
        context = ("game" if answering else "commands", self.phase, self.engine.round_id, self.engine.action_id,
                   self.engine.attempts, self.voice_deadline is not None)
        allow = self.listener_ready and not self.speaking and now >= self.listen_after
        self.listener.set_context(context, self.language, allow)
        for event in self.listener.poll():
            if event[0] == "listener_ready":
                self.listener_ready = True
                self.log.write(self.engine,"offline_listener_ready",seconds=now-self.started_at)
                if self.voice_deadline is not None:
                    self.voice_deadline = now + VOICE_ANSWER_TIMEOUT
                    self.listener.set_context(context, self.language, not self.speaking and now >= self.listen_after)
                    self.feedback.set(self.t("listening"))
            elif event[0] == "listener_error":
                requested = self.voice_deadline is not None
                self.cancel_voice_request()
                if requested:
                    self.feedback.set(self.t("voice_error"))
                self.report_error("voice_error",event[1])
                self.stop_listener()
                break
            elif event[0] == "heard" and self.listener.is_current(event):
                requested = self.voice_deadline is not None
                self.cancel_voice_request()
                self.heard(event[2], requested=requested)
                if requested:
                    # Only the first fresh utterance belongs to this button press.
                    self.listener.set_context(context, self.language, False)
                    break

    def translate(self):
        self.window.title(self.t("title"))
        for widget,key in self.static:
            widget.configure(text=self.t(key))
        default = self.t("system_audio")
        for key, box in self.audio_boxes.items():
            if self.setting_vars[key].get() == self.audio_default:
                self.setting_vars[key].set(default)
            box.configure(values=(default, *box.cget("values")[1:]))
        self.audio_default = default
        self.tabs.tab(self.play_tab,text=self.t("game")); self.tabs.tab(self.settings_tab,text=self.t("robot_settings"))
        self.tree.heading("name",text=self.t("remembered_objects"))
        self.tree.heading("evidence",text=self.t("evidence"))
        for key in ("object","result","points"):
            self.summary_table.heading(key,text=self.t(key))
        self.errors.set(self.error_text())
        self.last_table = None
        self.update_summary()

    def show(self,phase):
        self.cancel_voice_request()
        if self.microphone_test is not None:
            self.finish_microphone_test("")
        for view in self.views.values():
            view.grid_remove()
        self.phase = phase
        self.views[phase].grid(row=0,column=1,sticky="nsew")
        self.tabs.select(self.play_tab)

    def change_language(self):
        language = self.language_var.get()
        if language == self.language:
            return
        self.stop_speech()
        self.language = language; self.speech.language = language
        effects = self.engine.set_language(language,time.monotonic())
        self.translate(); self.apply(effects)

    def toggle_audio(self):
        self.speech.enabled = self.audio_var.get()
        if not self.audio_var.get() and self.speaking:
            rid,aid = self.engine.round_id,self.engine.action_id
            self.stop_speech()
            if self.engine.state == State.SPEAKING:
                self.apply(self.engine.speech_done(rid,aid,time.monotonic()))

    def stop_speech(self,restore_dialog=True):
        self.cancel_voice_request()
        self.speech_epoch += 1
        self.speech.cancel(); self.speaking = False
        if restore_dialog:
            remaining,self.dialog_remaining=self.dialog_remaining,None
            if remaining is not None and self.engine.state==State.WAITING_ANSWER and not self.policy.paused:
                self.engine.deadline=time.monotonic()+remaining
        self.listen_after = time.monotonic()+.6
        if self.listener:
            self.listener.set_context(("cancel",self.speech_epoch),self.language,False)
        if self.robot:
            self.robot.set_emotion("neutral",False)

    def speak(self,text,kind="dialog",round_id="",action_id=""):
        self.stop_speech(restore_dialog=kind!="dialog")
        epoch = self.speech_epoch
        self.speaking = True
        self.speech_kind = kind
        self.last_dialog = time.monotonic()
        self.robot.set_emotion("neutral",True)
        speaker = self.selected_audio("speaker") if kind == "test" else self.config.get("speaker")
        self.speech.say(text,lambda error:self.post(("spoken",epoch,kind,round_id,action_id,error)),
                        speaker=speaker,force=kind == "test")

    def say_dialog(self,key,**values):
        if self.closed:
            return
        if self.engine.state == State.WAITING_ANSWER and self.engine.deadline is not None:
            self.dialog_remaining = max(0,self.engine.deadline-time.monotonic())
            self.engine.deadline = None
        self.status_key = key
        self.dialog_message = (key,values)
        self.status.set(self.t(key,**values))
        self.speak(self.t(key,**values))

    def apply(self,effects):
        for effect in effects:
            if effect.kind in {"message","speak"}:
                self.clue.set(effect.value)
                if effect.kind == "speak":
                    self.speak(effect.value,"round",effect.round_id,effect.action_id)
            elif effect.kind == "result":
                self.record(effect.value=="won")
            elif effect.kind == "cancel_actions":
                self.stop_speech()
        self.publish_round()

    def publish_round(self):
        bridge = getattr(self,"bridge",None)
        if bridge:
            bridge.publish("round",dict(round_id=self.engine.round_id,state=self.engine.state.value,language=self.language,
                                        phase=self.phase,paused=self.policy.paused))

    def remember_scene(self):
        for view in self.scene.get("cameras",(self.scene,)):
            for frame, detections in view.get("memory_observations", ()):
                try:
                    self.memory.remember(frame.image,detections)
                except OSError as error:
                    self.report_error("memory_error",error)

    def game_data(self):
        saved = self.memory.scene(self.language)
        if saved is None:
            return {"frame":None,"detections":()}
        return {"frame":Frame(saved.image,saved.id,saved.captured_at),"detections":saved.detections}

    def reset_objects(self):
        # Ending the round also discards its immutable snapshot and answer target.
        self.robot.stop()
        self.observe()
        self.round_snapshot = None
        self.advance_at = None
        self.want_start = False
        try:
            self.memory.clear()
        except OSError as error:
            self.report_error("memory_error",error)
        if self.sensor:
            if hasattr(self.sensor,"reset_objects"):
                self.sensor.reset_objects()
            else:
                with self.sensor.lock:
                    self.sensor.generation += 1
                    self.sensor.frame = None
                    self.sensor.tracker.clear()
                    self.sensor.extended_references.clear()
            self.scene = self.sensor.snapshot()
        else:
            self.scene = dict(self.scene,detections=(),cameras=())
        self.selected_id = None
        self.last_table = None
        self.log.write(self.engine,"object_memory_reset")

    def start_game(self):
        if self.speaking:
            return
        self.remember_scene()
        data = self.game_data()
        required = 3 if self.mode_var.get()=="memory" else 2 if int(self.rounds_var.get())>1 else 1
        if data["frame"] is None or len({d.class_id for d in data["detections"]}) < required:
            self.want_start = True
            self.robot.arm_gesture("invite")
            self.say_dialog("show_objects",count=required)
            return
        try:
            chosen = self.selected_id if self.selected_id in {d.id for d in data["detections"]} else None
            self.session = GameSession(data["detections"],int(self.rounds_var.get()),self.difficulty_var.get(),self.mode_var.get(),chosen)
        except ValueError as error:
            self.report_error("need_objects",error); return
        self.want_start = False
        self.policy.accept()
        self.robot.resume(); self.robot.gesture("greet",with_arm=True)
        self.prepare_round()

    def prepare_round(self):
        data = self.game_data()
        needed = 3 if self.session.mode=="memory" else 2 if self.session.rounds>1 else 1
        if data["frame"] is None or len({d.class_id for d in data["detections"]}) < needed:
            self.advance_at = time.monotonic()+1
            self.status_key = "waiting_objects"
            return
        self.session.pool = tuple(data["detections"])
        target = self.session.next()
        if target is None:
            return
        frame = data["frame"]
        self.round_snapshot = SceneSnapshot(frame.frame_id,frame.image.copy(),time.monotonic(),data["detections"])
        self.pause_reason = self.pause_remaining = None
        self.target_missing_since = None
        self.feedback.set(""); self.answer_entry.delete(0,"end")
        self.advance_at = None
        if self.session.mode == "memory":
            self.study_deadline = time.monotonic()+self.session.study_seconds
            self.show("study"); self.status_key = "study_help"
        else:
            self.begin_round()

    def begin_round(self):
        self.engine.configure(difficulty=self.session.difficulty,answer_timeout=self.session.rules.answer_seconds,
                              max_attempts=self.session.rules.attempts)
        self.show("game")
        self.apply(self.engine.start(time.monotonic()))
        self.apply(self.engine.accepted(self.session.current.class_id,self.engine.round_id,time.monotonic()))
        self.robot.gesture("ready",with_arm=True)
        self.status_key = "speaking"

    def record(self,won):
        if not self.session:
            return
        result = self.session.record(self.engine.round_id,won,self.engine.wrong_answers,self.engine.extra_hints)
        if result:
            self.feedback.set(self.t("correct",points=result["points"]) if won else self.t("lost"))
            self.robot.gesture("success" if won else "encourage", with_arm=True)
            self.robot.set_emotion("happiness" if won else "neutral")
            self.log.write(self.engine,"round_result",**result)

    def answer(self,text=None):
        if self.phase!="game" or self.engine.state!=State.WAITING_ANSWER or self.policy.paused or self.speaking:
            return
        value = self.answer_entry.get() if text is None else text
        self.cancel_voice_request()
        self.answer_entry.delete(0,"end")
        previous = self.engine.attempts
        effects = self.engine.answer(value,self.engine.round_id,time.monotonic())
        self.apply(effects)
        spoken = any(effect.kind == "speak" for effect in effects)
        result = any(effect.kind == "result" for effect in effects)
        if self.engine.attempts > previous and not result:
            hint = intent(value)=="hint" or normalize(value)=="next"
            self.feedback.set(self.t("extra_hint") if hint else
                              self.t("wrong",left=self.engine.max_attempts-self.engine.attempts))
            if hint:
                self.robot.gesture("ready",with_arm=True)
            else:
                self.robot.gesture("encourage", with_arm=True)
        elif spoken and not result:
            self.robot.arm_gesture("ready")
        elif effects and not (spoken or result):
            self.say_dialog("ambiguous")

    def schedule_advance(self, now):
        # In memory mode the next study countdown is the between-round break.
        studying_next = self.session and self.session.mode == "memory" and not self.session.complete
        self.advance_at = now if studying_next else now + ROUND_BREAK_SECONDS

    def advance(self):
        if not self.session:
            return
        if self.session.complete:
            self.policy.finish(time.monotonic())
            self.show("summary"); self.update_summary()
            self.robot.arm_gesture("farewell")
            self.say_dialog("series_finished",score=self.session.score)
        else:
            self.prepare_round()

    def update_summary(self):
        if not self.session:
            return
        self.summary_text.set(self.t("summary_score",score=self.session.score,wins=sum(r["won"] for r in self.session.results),total=len(self.session.results)))
        self.summary_table.delete(*self.summary_table.get_children())
        for result in self.session.results:
            self.summary_table.insert("","end",values=(self.catalog.cards[result["object_id"]].names[self.language],
                self.t("win" if result["won"] else "loss"),result["points"]))

    def observe(self):
        self.stop_speech()
        self.robot.cancel_arm_gesture()
        self.apply(self.engine.cancel())
        self.session = None
        self.policy.finish(time.monotonic())
        self.pause_reason = None
        self.show("observe"); self.status_key = "observing"

    def end_series(self):
        if self.session and self.phase in {"study","game"}:
            self.robot.cancel_arm_gesture()
            self.apply(self.engine.cancel())
            self.session.aborted = True
            self.policy.finish(time.monotonic())
            self.show("summary"); self.update_summary()
            self.advance_at = None

    def stop_robot(self):
        self.stop_speech(); self.robot.stop()
        self.end_series()
        self.want_start = False
        self.policy.paused = True
        self.status_key = "robot_stopped"

    def pause(self,key="paused"):
        if self.policy.paused:
            return
        rid,aid = self.engine.round_id,self.engine.action_id
        self.stop_speech(); self.robot.stop()
        if self.engine.state == State.SPEAKING:
            self.apply(self.engine.speech_done(rid,aid,time.monotonic()))
        self.pause_remaining = max(0,self.engine.deadline-time.monotonic()) if self.engine.deadline is not None else None
        self.engine.deadline = None
        self.policy.paused = True
        self.pause_reason = key
        self.say_dialog(key)

    def resume(self):
        if self.pause_reason=="target_missing" and self.session and self.session.current.id not in {d.id for d in self.game_data()["detections"]}:
            self.say_dialog("target_missing"); return
        self.policy.paused = False; self.pause_reason = None
        self.robot.resume()
        if self.phase=="game" and self.pause_remaining is not None:
            self.engine.deadline = time.monotonic()+self.pause_remaining
        if self.phase=="study":
            self.study_deadline = time.monotonic()+self.session.study_seconds
        self.pause_remaining = None
        self.status_key = "observing" if self.phase in {"observe","summary"} else "robot_listening"

    def heard(self,text,requested=False):
        command,now = intent(text),time.monotonic()
        if command=="stop":
            self.stop_robot(); return
        if self.speaking or time.monotonic()<self.listen_after:
            return
        self.policy.observe(True,now)
        if command in {"english","slovak"}:
            self.language_var.set("en" if command=="english" else "sk"); self.change_language(); return
        if command=="pause":
            self.pause(); return
        if command=="resume":
            self.resume(); return
        if self.policy.paused:
            if command=="next" and self.pause_reason=="target_missing" and self.session:
                self.policy.paused=False; self.pause_reason=None; self.robot.resume()
                self.record(False); self.apply(self.engine.cancel()); self.advance()
            return
        if command=="wake":
            self.awake_until=now+15
            self.policy.observe(True,now)
            self.say_dialog("wake_reply"); return
        if self.phase in {"observe","summary"}:
            addressed = any(word in normalize(text).split() for word in ("nico","niko"))
            invited = self.policy.invited_at is not None
            if command=="start" and (addressed or invited or now<self.awake_until) or command=="yes" and invited:
                self.policy.observe(True,now)
                self.start_game()
            elif command=="no" and (invited or self.want_start):
                self.policy.decline(now); self.want_start=False; self.say_dialog("invitation_declined")
            return
        if self.phase=="game":
            if command=="next" and self.engine.state in {State.WON,State.LOST,State.CANCELLED}:
                self.advance_at=None; self.advance()
            elif self.engine.state == State.WAITING_ANSWER:
                if command in {"repeat","hint","giveup"}:
                    self.answer({"repeat":"repeat","hint":"next","giveup":"give up"}[command])
                else:
                    candidate=voice_answer(text,self.catalog,self.language)
                    if candidate is None:
                        if requested:
                            self.feedback.set(self.t("voice_unmatched", text=text))
                    else:self.answer(candidate)

    def apply_settings(self):
        if self.phase in {"study","game"}:
            self.status_key="settings_after_game"; return
        values = {key:var.get().strip() for key,var in self.setting_vars.items()}
        try:
            if self.microphone_test is not None:
                self.finish_microphone_test("")
            values["microphone"] = self.selected_audio("microphone")
            values["speaker"] = self.selected_audio("speaker")
            values["led_port"] = values["led_port"] or None
            values["motor_profile"] = values["motor_profile"] or None
            if values["motor_profile"]:
                from .embodiment import MotionProfile
                values["motor_profile"]=str(Path(values["motor_profile"]).expanduser().resolve())
                MotionProfile(values["motor_profile"])
            values.update(auto_invite=self.invite_var.get(),microphone_enabled=self.listen_var.get(),
                          extended_detection=self.extended_var.get(),difficulty=self.difficulty_var.get(),
                          rounds=int(self.rounds_var.get()),game_mode=self.mode_var.get(),language=self.language)
            path = Path(getattr(self.args,"robot_config",None) or ROOT/"configs/robot.local.json")
            if values["motor_profile"]:
                try:
                    relative = os.path.relpath(values["motor_profile"], path.resolve().parent)
                except ValueError:
                    relative = None
            else:
                relative = None
            persisted = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            persisted.update(values)
            if relative is not None:
                persisted["motor_profile"] = relative

            profile = self.robot.profile
            motor_changed = values["motor_profile"] != (str(profile.path) if profile else None)
            robot_state = self.robot.snapshot()
            reconnect_robot = (motor_changed or values["led_port"] != self.config.get("led_port")
                               or "fault" in (robot_state["state"], robot_state["led"]))
            reconnect_camera = (
                self.sensor is None
                or values["camera"] != str(self.config.get("camera", "auto"))
                or values["camera_secondary"] != str(self.config.get("camera_secondary", "auto"))
                or values["extended_detection"] != self.config.get("extended_detection", True)
            )
            reconnect_listener = (
                values["microphone"] != self.config.get("microphone")
                or values["microphone_enabled"] != self.config.get("microphone_enabled", True)
                or (values["microphone_enabled"] and self.listener is None and self.listener_start_id is None)
            )
            if reconnect_robot and not self.robot.close():
                raise RuntimeError("Previous hardware owner is still blocked; reconnect refused")
            path.write_text(json.dumps(persisted, indent=2, ensure_ascii=False), encoding="utf-8")
            self.config.update(values)
            self.stop_speech()
            if reconnect_robot:
                self.robot = RobotController(values["motor_profile"], values["led_port"], self.post)
                for key in ("robot_error", "led_error", "arm_error", "arm_partial", "motion_rejected"):
                    self.error_keys.discard(key)
                    self.error_details.pop(key, None)
            if reconnect_camera:
                self.robot.clear_focus()
                if self.sensor:
                    self.sensor.stop()
                self.sensor = None
                self.start_camera()
            if reconnect_listener:
                self.stop_listener()
                self.listener_start_id = self.window.after(1200, self.start_listener)
            self.errors.set(self.error_text())
            self.status_key = "settings_saved"
        except Exception as error:
            self.report_error("settings_error",error)

    def disconnect_camera(self):
        if self.sensor:
            if self.sensor.enabled:
                self.sensor.disconnect()
            else:
                source = self.setting_vars["camera"].get().strip()
                self.sensor.reconnect(source)
        self.selected_id = None

    def choose_row(self,event=None):
        rows = self.tree.selection()
        if rows and self.phase=="observe":
            self.selected_id=rows[0]

    def click_box(self,event,index=0):
        transform=self.camera_transforms.get(index)
        if not transform:
            return
        scale, x, y, left, top, width, height = transform
        if not (x <= event.x < x+width and y <= event.y < y+height):
            return
        px, py = left + (event.x-x)/scale, top + (event.y-y)/scale
        cameras=self.scene.get("cameras",(self.scene,))
        if index>=len(cameras):return
        hits=[d for d in cameras[index]["detections"] if d.box[0]<=px<=d.box[2] and d.box[1]<=py<=d.box[3]]
        if hits:
            chosen=min(hits,key=lambda d:(d.box[2]-d.box[0])*(d.box[3]-d.box[1]))
            self.selected_id=self.memory.identifier(chosen.class_id)
            if self.tree.exists(self.selected_id): self.tree.selection_set(self.selected_id)

    def render_image(self, canvas, image, detections=(), zoom=1):
        from PIL import Image,ImageTk,ImageDraw,ImageFont
        width,height=max(10,canvas.winfo_width()),max(10,canvas.winfo_height())
        h, w = image.shape[:2]
        crop_w, crop_h = max(1, w//zoom), max(1, h//zoom)
        left, top = (w-crop_w)//2, (h-crop_h)//2
        right, bottom = left+crop_w, top+crop_h
        scale = min(width/crop_w, height/crop_h)
        crop = image[top:bottom, left:right, ::-1]
        picture = Image.fromarray(crop).resize((max(1, round(crop_w*scale)), max(1, round(crop_h*scale))))
        draw=ImageDraw.Draw(picture)
        try: font=ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",14)
        except OSError:
            try: font=ImageFont.truetype("DejaVuSans.ttf",14)
            except OSError: font=ImageFont.load_default()
        for d in detections:
            x1, y1, x2, y2 = d.box
            if x2 <= left or x1 >= right or y2 <= top or y1 >= bottom:
                continue
            box = tuple(round((value-offset)*scale)
                        for value, offset in zip(d.box, (left, top, left, top)))
            color="#77eead" if d.id==self.selected_id or self.memory.identifier(d.class_id)==self.selected_id else "#ffd080"
            draw.rectangle(box,outline=color,width=2)
            name=self.catalog.cards[d.class_id].names[self.language]
            draw.text((max(0,box[0])+2,max(0,box[1]-19)),name,font=font,fill=color,stroke_width=1,stroke_fill="#152635")
        x,y=(width-picture.width)//2,(height-picture.height)//2
        canvas.delete("all"); canvas._photo=ImageTk.PhotoImage(picture)
        canvas.create_image(x,y,anchor="nw",image=canvas._photo)
        if canvas in self.camera_canvases:
            index = self.camera_canvases.index(canvas)
            self.camera_transforms[index] = (scale, x, y, left, top, picture.width, picture.height)

    def handle(self,event):
        kind=event[0]
        if kind=="spoken":
            _,epoch,purpose,rid,aid,error=event
            if epoch!=self.speech_epoch:
                return
            self.speaking=False; self.listen_after=time.monotonic()+.6
            self.robot.set_emotion("happiness" if self.engine.state==State.WON else "neutral")
            if error:
                self.report_error("audio_error",error)
            elif self.speech.enabled or purpose == "test":
                self.error_keys.discard("audio_error")
                self.error_details.pop("audio_error",None)
                self.errors.set(self.error_text())
                if purpose == "test":
                    self.status_key = "voice_ok"
            if purpose=="round":
                self.apply(self.engine.speech_done(rid,aid,time.monotonic()))
                self.robot.set_emotion("happiness" if self.engine.state==State.WON else "neutral")
                if self.engine.state in {State.WON,State.LOST}:
                    self.schedule_advance(time.monotonic())
            elif self.dialog_remaining is not None and not self.policy.paused:
                self.engine.deadline=time.monotonic()+self.dialog_remaining
                self.dialog_remaining=None
        elif kind=="skeleton_ready":
            self.skeleton.model=event[1]
        elif kind=="sensor_error":
            self.report_error(event[1],event[2])
        elif kind in {"robot_error", "led_error", "arm_error", "arm_partial", "motion_rejected"}:
            self.report_error(kind, event[1])
        elif kind == "motion_ready":
            self.error_keys.discard("motion_rejected")
            self.error_details.pop("motion_rejected", None)
            self.errors.set(self.error_text())
        elif kind=="robot_ready":
            self.log.write(self.engine,"robot_connected",angles=event[1])
        elif kind=="led_ready":
            self.log.write(self.engine,"led_connected",port=event[1])
        elif kind=="fast_ready":
            self.log.write(self.engine,"fast_model_ready",seconds=event[1])
        elif kind=="extended_ready":
            self.log.write(self.engine,"extended_model_ready")
        elif kind in {"camera_timing","camera_secondary_timing"}:
            self.log.write(self.engine,"camera_first_frame" if kind=="camera_timing" else "camera_secondary_first_frame",seconds=event[1],source=event[2])

    def poll(self):
        if self.closed: return
        try:
            while True: self.handle(self.events.get_nowait())
        except queue.Empty: pass
        now=time.monotonic()
        if self.sensor:
            self.scene=self.sensor.snapshot()
        data=self.scene
        self.remember_scene()
        pool=self.game_data()
        if self.sensor:
            self.disconnect_button.configure(text=self.t("disconnect" if self.sensor.enabled else "connect"))
        for index,view in enumerate(data.get("cameras",(data,))):
            if view["frame"] and view["status"]=="camera_live":
                self.error_keys.discard("camera_error" if index==0 else "camera_secondary_error")
        if data["generation"]!=self.last_generation:
            self.last_generation=data["generation"]
        visible={d.id for d in pool["detections"]}
        if self.selected_id not in visible: self.selected_id=None
        self.policy.observe(bool(data["people"]),now)
        ready=not self.speaking and now>=self.listen_after
        required=3 if self.mode_var.get()=="memory" else 2 if int(self.rounds_var.get())>1 else 1
        if self.want_start and ready and not self.policy.paused and len({d.class_id for d in pool["detections"]})>=required:
            self.start_game()
        action=self.policy.tick(now,len({d.class_id for d in pool["detections"]}),ready and self.invite_var.get() and self.phase in {"observe","summary"})
        if action=="invite":
            self.robot.gesture("greet")
            self.robot.arm_gesture("invite")
            self.say_dialog("invitation")
        elif action=="player_left" and self.phase in {"game","study"}:
            self.policy.paused=False; self.pause("player_left")
        elif action=="invitation_expired":
            self.status_key="observing"
        if self.phase=="study" and not self.policy.paused:
            self.study_text.set(self.t("study_timer",seconds=max(0,int(self.study_deadline-now+1))))
            if now>=self.study_deadline: self.begin_round()
        if self.phase=="game" and not self.policy.paused:
            before=self.engine.state
            self.apply(self.engine.tick(now))
            if before==State.WAITING_ANSWER and self.engine.state==State.CANCELLED:
                self.record(False); self.feedback.set(self.t("timeout")); self.schedule_advance(now)
            if self.engine.state in {State.SPEAKING,State.WAITING_ANSWER} and self.session.current.id not in visible:
                if self.target_missing_since is None: self.target_missing_since=now
                elif now-self.target_missing_since>3: self.pause("target_missing")
            else: self.target_missing_since=None
        if self.advance_at is not None and now>=self.advance_at and not self.policy.paused and not self.speaking:
            self.advance_at=None; self.advance()
        focus_frame = data.get("people_frame", data["frame"])
        if data["people"] and focus_frame is not None and not self.policy.paused:
            box = data["people"][0]
            h, w = focus_frame.image.shape[:2]
            self.robot.look((box[0]+box[2])/(2*w), (box[1]+.2*(box[3]-box[1]))/h,
                            observed_at=focus_frame.timestamp)
        else:
            self.robot.clear_focus()
        self.poll_listener(now)
        if self.bridge:
            if data["frame"]: self.bridge.frame(data["frame"].image)
            command = self.bridge.answer(self.engine.round_id)
            if command is not None: self.heard(command)
        if now-self.last_render>.12:
            self.render(now)
            self.last_render=now
        self.publish_round()
        self.poll_id=self.window.after(50,self.poll)

    def render(self,now):
        data=self.scene
        if self.policy.paused:
            key=self.pause_reason or "robot_stopped"
        elif self.speaking: key="speaking"
        elif self.phase=="study": key="study_help"
        elif self.phase=="game": key="robot_listening" if self.listener_ready else "observing"
        else: key="robot_listening" if self.listener_ready else "observing"
        if self.policy.invited_at is not None and not self.speaking:
            key="invitation"
        elif self.status_key in {"waiting_objects","settings_after_game","settings_saved","voice_ok"} and not self.speaking:
            key=self.status_key
        if not self.policy.paused and self.dialog_message and self.speech_kind=="dialog" and now-self.last_dialog<15:
            dialog,values=self.dialog_message
            self.status.set(self.t(dialog,**values))
        else:
            self.status.set(self.t(key))
        self.errors.set(self.error_text())
        cameras=data.get("cameras",(data,))
        for index,canvas in enumerate(self.camera_canvases):
            view=cameras[index] if index<len(cameras) else None
            frame=view["frame"] if view else None
            if frame:
                zoom = 4 if index == 1 and self.secondary_zoom.get() else 1
                self.render_image(canvas, frame.image, view["detections"] if self.phase != "game" else (), zoom)
            else:
                canvas.delete("all")
                self.camera_transforms.pop(index,None)
                canvas.create_text(max(10,canvas.winfo_width())/2,max(10,canvas.winfo_height())/2,
                                   text=self.t(view["status"] if view else "camera_off"),
                                   fill="white",width=max(100,canvas.winfo_width()-20))
        if self.phase=="observe":
            pool=self.game_data()
            seen={d.class_id for view in cameras for d in view["detections"]}
            table=tuple((d.id,d.class_id,d.class_id in seen) for d in pool["detections"])
            if table!=self.last_table:
                self.tree.delete(*self.tree.get_children())
                for d in pool["detections"]:
                    self.tree.insert("","end",iid=d.id,values=(self.catalog.cards[d.class_id].names[self.language],
                                     self.t("in_view" if d.class_id in seen else "remembered")))
                self.last_table=table
            if self.selected_id and self.tree.exists(self.selected_id):
                self.tree.selection_set(self.selected_id)
                chosen=next(d for d in pool["detections"] if d.id==self.selected_id)
                self.selection_text.set(self.t("chosen_instance",name=self.catalog.cards[chosen.class_id].names[self.language]))
            else:self.selection_text.set(self.t("auto_selection"))
            self.camera_info.set(self.t("saved_metrics",count=len(pool["detections"]))+" · "+self.t(data["detector"]))
            self.start_button.configure(state="normal" if pool["detections"] and not self.speaking else "disabled")
        elif self.phase=="study" and self.round_snapshot:
            self.render_image(self.study_canvas,self.round_snapshot.image)
        if self.phase=="game":
            self.round_text.set(self.t("round_status",current=self.session.started,total=self.session.rounds,score=self.session.score))
            self.attempts_text.set(self.t("attempts",left=max(0,self.engine.max_attempts-self.engine.attempts),total=self.engine.max_attempts,hint=self.engine.hint_index+1))
            left=max(0,self.engine.deadline-now) if self.engine.deadline is not None else 0
            self.timer_text.set(self.t("timer",seconds=int(left+1)) if self.engine.deadline is not None else "")
            self.timer["value"]=100*left/self.engine.answer_timeout if self.engine.deadline else 0
            enabled=self.engine.state==State.WAITING_ANSWER and not self.policy.paused and not self.speaking
            self.answer_entry.configure(state="normal" if enabled else "disabled")
            self.answer_button.configure(state="normal" if enabled else "disabled")
            if self.voice_button:
                can_listen = enabled and now >= self.listen_after and self.voice_deadline is None
                self.voice_button.configure(state="normal" if can_listen else "disabled")
        robot=self.robot.snapshot()
        if self.arm_var.get()!=robot["arm_enabled"]:
            self.arm_var.set(robot["arm_enabled"])
        self.arm_check.state(["!disabled" if robot["arm_available"] and (robot["arm_enabled"] or not robot["halted"]) else "disabled"])
        available=list(self.robot.profile.limits) if self.robot.profile else list(robot["pose"])
        if tuple(self.joint_box.cget("values"))!=tuple(available):
            self.joint_box.configure(values=available)
        motor=self.t("physical_feedback" if robot["physical"] and now-robot["measured_at"]<1 else "simulation_feedback" if not robot["physical"] else "stale_feedback")
        if robot["physical"]:
            motor += " (" + ", ".join(robot.get("joints",())) + ")"
        self.robot_status.set(motor+"\n"+self.t("robot_connection",state=self.t("hardware_"+robot["state"]),led=self.t("hardware_"+robot["led"])))
        self.skeleton.render(robot["pose"],robot["emotion"])

    def close(self):
        if self.closed: return
        self.stop_speech(); self.robot.stop()
        self.closed=True
        if self.microphone_test is not None:
            self.finish_microphone_test("")
        self.window.after_cancel(self.poll_id)
        self.stop_listener()
        if self.sensor: self.sensor.stop()
        self.robot.close()
        self.log.file.close()
        self.window.destroy()
