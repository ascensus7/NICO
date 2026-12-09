"""One Tk window. Setup, study, game and results are mutually exclusive views."""
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
from .catalog import normalize
from .engine import RoundEngine, State, COMMANDS
from .i18n import tr
from .autonomy import voice_answer
from .listening import OfflineListener, VOICE_ANSWER_TIMEOUT, VOICE_STARTUP_TIMEOUT
from .paths import ROOT
from .robot import DummyRobot, NicoRobotAdapter, SimulatorRobot
from .scene import SceneSelection, SceneSnapshot, Detection
from .session import GameSession, RULES
from .speech import SpeechOutput


class EventLog:
    def __init__(self):
        directory = ROOT / "runs"
        directory.mkdir(exist_ok=True)
        self.file = (directory / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")+".jsonl")).open("w",encoding="utf-8")

    def write(self, engine, event, **fields):
        self.file.write(json.dumps({"time":datetime.now(timezone.utc).isoformat(),"event":event,
                                   "round_id":engine.round_id,"state":engine.state.value,**fields})+"\n")
        self.file.flush()


class Application:
    def __init__(self, window, catalog, config, args, load_models=True):
        self.window, self.catalog, self.config, self.args = window, catalog, config, args
        self.language = config.get("language","sk")
        self.engine = RoundEngine(catalog,self.language)
        self.log = EventLog()
        self.events = queue.Queue(maxsize=32)
        self.closed = False
        self.model = None
        self.model_loading = False
        self.camera = None
        self.camera_generation = self.request_id = 0
        self.preview_lock = threading.Lock()
        self.preview = None
        self.scan_busy = False
        self.scan_started = 0
        self.scan_image = None
        self.selection = SceneSelection(config.get("snapshot_max_age",120))
        self.session = None
        self.session_snapshot = None
        self.question_started = None
        self.study_deadline = None
        self.phase = "setup"
        self.static_text = []
        self.messages = {}
        self.hardware_errors = set()
        self.listener = None
        self.voice_deadline = None
        self.voice_round_remaining = None
        self.voice_candidate = None
        self.bridge = None
        speech = SpeechOutput(self.language,not args.no_audio,config.get("speech_timeout",60))
        robot_error = None
        try:
            if args.mode == "nico":
                self.robot = NicoRobotAdapter(speech,getattr(args,"robot_profile",None))
            elif args.mode == "simulator":
                self.robot = SimulatorRobot(speech,config["clip_directory"])
            else:
                self.robot = DummyRobot(speech)
        except Exception as error:
            self.robot = DummyRobot(speech)
            robot_error = error
        self.build()
        if robot_error:
            self.error("robot_error",robot_error)
        if getattr(args,"thriss_root",None):
            try:
                from .thriss import ThrissBridge
                self.bridge = ThrissBridge(args.thriss_root)
            except Exception as error:
                self.error("bridge_error",error)
        if args.mode == "demo":
            self.make_demo()
        elif load_models:
            self.load_model()
        self.show("setup")
        window.protocol("WM_DELETE_WINDOW",self.close)
        window.bind("<Escape>",lambda event:self.abort())
        window.bind("<Return>",lambda event:self.answer() if self.phase == "game" else None)
        self.poll_id = window.after(40,self.poll)

    def t(self,key,**values):
        return tr(self.language,key,**values)

    def label(self,parent,key,**kwargs):
        widget = ttk.Label(parent,text=self.t(key),**kwargs)
        self.static_text.append((widget,key))
        return widget

    def button(self,parent,key,command,**kwargs):
        widget = ttk.Button(parent,text=self.t(key),command=command,**kwargs)
        self.static_text.append((widget,key))
        return widget

    def message(self, variable, key, **values):
        self.messages[str(variable)] = (variable,key,values)
        variable.set(self.t(key,**values))

    def build(self):
        w = self.window
        w.title(self.t("title"))
        w.geometry("1180x780")
        w.minsize(980,680)
        style = ttk.Style(w)
        style.configure("TButton",padding=(9,6))
        style.configure("Heading.TLabel",font=("Segoe UI",19,"bold"))
        header = ttk.Frame(w,padding=(15,10))
        header.pack(fill="x")
        self.label(header,"title",style="Heading.TLabel").pack(side="left")
        self.language_var = tk.StringVar(value=self.language)
        for value, caption in [("sk","Slovenčina"),("en","English")]:
            ttk.Radiobutton(header,text=caption,value=value,variable=self.language_var,command=self.change_language).pack(side="left",padx=8)
        self.audio_var = tk.BooleanVar(value=not self.args.no_audio)
        audio = ttk.Checkbutton(header,text=self.t("audio"),variable=self.audio_var,command=self.toggle_audio)
        self.static_text.append((audio,"audio"))
        audio.pack(side="right")
        self.button(header,"stop",self.close).pack(side="right",padx=8)
        self.badge = ttk.Label(w,foreground="#9b2437")
        self.badge.pack(fill="x",padx=15)
        self.hardware_status = tk.StringVar()
        self.hardware_label = ttk.Label(w,textvariable=self.hardware_status,wraplength=1100,foreground="#9b2437")
        self.container = ttk.Frame(w,padding=(15,6))
        self.container.pack(fill="both",expand=True)
        self.container.rowconfigure(0,weight=1)
        self.container.columnconfigure(0,weight=1)
        self.views = {name:ttk.Frame(self.container) for name in ("setup","study","game","summary")}
        self.notice = tk.StringVar()
        ttk.Label(w,textvariable=self.notice,wraplength=1100,foreground="#9b2437",padding=(15,8)).pack(fill="x")
        self.build_setup()
        self.build_study()
        self.build_game()
        self.build_summary()
        self.retranslate()

    def build_setup(self):
        page = self.views["setup"]
        page.rowconfigure(2,weight=1)
        page.columnconfigure(0,weight=3)
        page.columnconfigure(1,weight=2)
        bar = ttk.Frame(page)
        bar.grid(row=0,column=0,columnspan=2,sticky="ew",pady=6)
        self.label(bar,"camera").pack(side="left")
        initial = "" if self.args.mode == "nico" and getattr(self.args,"camera",None) is None else str(self.config.get("camera",0))
        self.source_var = tk.StringVar(value=initial)
        self.source_entry = ttk.Entry(bar,textvariable=self.source_var,width=28)
        self.source_entry.pack(side="left",padx=8,fill="x",expand=True)
        self.camera_button = self.button(bar,"connect",self.toggle_camera)
        self.camera_button.pack(side="left",padx=5)
        self.scan_button = self.button(bar,"scan",self.scan)
        self.scan_button.pack(side="left",padx=5)
        self.camera_status = tk.StringVar()
        ttk.Label(page,textvariable=self.camera_status,wraplength=1050).grid(row=1,column=0,columnspan=2,sticky="w",pady=5)
        self.camera_canvas = tk.Canvas(page,width=640,height=360,bg="#172d3b",highlightthickness=0)
        self.camera_canvas.grid(row=2,column=0,sticky="nsew",padx=(0,12))
        self.camera_canvas.bind("<Button-1>",self.click_box)
        side = ttk.Frame(page)
        side.grid(row=2,column=1,sticky="nsew")
        self.tree = ttk.Treeview(side,columns=("object","status"),show="headings",height=9,selectmode="browse")
        self.tree.column("object",width=205)
        self.tree.column("status",width=130)
        self.tree.pack(fill="both",expand=True)
        self.tree.bind("<<TreeviewSelect>>",self.choose_row)
        self.selected_text = tk.StringVar()
        ttk.Label(side,textvariable=self.selected_text,wraplength=380,foreground="#145474").pack(fill="x",pady=8)
        self.label(side,"evidence_note",wraplength=380).pack(fill="x",pady=6)
        self.label(side,"setup_help",wraplength=380).pack(fill="x",pady=6)
        self.image_kind = tk.StringVar()
        ttk.Label(page,textvariable=self.image_kind,wraplength=1100,foreground="#145474").grid(row=3,column=0,columnspan=2,sticky="w",pady=3)
        self.scan_progress = ttk.Progressbar(page,mode="indeterminate")
        self.scan_progress.grid(row=4,column=0,columnspan=2,sticky="ew",pady=7)
        settings = ttk.Frame(page)
        settings.grid(row=5,column=0,columnspan=2,sticky="ew",pady=6)
        self.difficulty_var = tk.StringVar(value="normal")
        self.label(settings,"difficulty").grid(row=0,column=0,padx=5)
        for col,level in enumerate(("easy","normal","hard"),1):
            radio = ttk.Radiobutton(settings,text=self.t(level),variable=self.difficulty_var,value=level,command=self.change_rules)
            self.static_text.append((radio,level))
            radio.grid(row=0,column=col,padx=6)
        self.label(settings,"mode").grid(row=0,column=4,padx=8)
        self.mode_box = ttk.Combobox(settings,state="readonly",width=13)
        self.mode_box.grid(row=0,column=5,padx=5)
        self.label(settings,"rounds").grid(row=0,column=6,padx=6)
        self.rounds_var = tk.StringVar(value="5")
        ttk.Combobox(settings,state="readonly",values=[1,5,10],textvariable=self.rounds_var,width=4).grid(row=0,column=7)
        self.label(settings,"answer_time").grid(row=1,column=0,columnspan=2,padx=5,pady=8)
        self.timeout_var = tk.StringVar(value="45")
        ttk.Combobox(settings,state="readonly",values=[20,30,45,60,90,120],textvariable=self.timeout_var,width=6).grid(row=1,column=2)
        self.voice_test_button = self.button(settings,"voice_test",self.test_voice)
        self.voice_test_button.grid(row=1,column=3,padx=8)
        self.reload_button = self.button(settings,"reload",self.load_model)
        self.reload_button.grid(row=1,column=4,columnspan=2,padx=8)
        self.start_button = self.button(settings,"start_series",self.start_session)
        self.start_button.grid(row=1,column=6,columnspan=2,padx=8)
        self.rules_text = tk.StringVar()
        ttk.Label(page,textvariable=self.rules_text,wraplength=1100).grid(row=6,column=0,columnspan=2,sticky="w")

    def build_study(self):
        page = self.views["study"]
        self.label(page,"study_title",style="Heading.TLabel").pack(pady=10)
        self.label(page,"study_help",wraplength=950).pack(pady=8)
        self.study_timer = tk.StringVar()
        ttk.Label(page,textvariable=self.study_timer,font=("Segoe UI",18,"bold")).pack(pady=8)
        self.study_canvas = tk.Canvas(page,width=850,height=400,bg="#172d3b",highlightthickness=0)
        self.study_canvas.pack(fill="both",expand=True)
        self.button(page,"abort",self.abort).pack(pady=8)

    def build_game(self):
        page = self.views["game"]
        self.round_text = tk.StringVar()
        ttk.Label(page,textvariable=self.round_text,font=("Segoe UI",16,"bold")).pack(pady=8)
        self.face = tk.Canvas(page,width=190,height=65,highlightthickness=0)
        self.face.pack()
        self.clue = tk.StringVar()
        self.clue_label = tk.Label(page,textvariable=self.clue,wraplength=950,font=("Segoe UI",17),bg="#eef5fa",fg="#16394e",padx=20,pady=15,justify="left")
        self.clue_label.pack(fill="x",pady=10)
        page.bind("<Configure>",lambda event:self.clue_label.configure(wraplength=max(250,min(950,event.width-45))))
        self.game_status = tk.StringVar()
        ttk.Label(page,textvariable=self.game_status).pack(pady=3)
        self.timer_var = tk.StringVar()
        ttk.Label(page,textvariable=self.timer_var,font=("Segoe UI",13,"bold")).pack()
        self.timer_bar = ttk.Progressbar(page,maximum=100)
        self.timer_bar.pack(fill="x",padx=80,pady=6)
        self.label(page,"answer_label").pack()
        self.entry = ttk.Entry(page,font=("Segoe UI",17),width=40,justify="center")
        self.entry.pack(pady=7)
        controls = ttk.Frame(page)
        controls.pack(pady=4)
        self.answer_button = self.button(controls,"answer",self.answer)
        self.repeat_button = self.button(controls,"repeat",lambda:self.answer("repeat"))
        self.hint_button = self.button(controls,"next_hint",lambda:self.answer("next"))
        self.giveup_button = self.button(controls,"give_up",lambda:self.answer("give up"))
        for button in (self.answer_button,self.repeat_button,self.hint_button,self.giveup_button):
            button.pack(side="left",padx=5)
        self.feedback = tk.StringVar()
        ttk.Label(page,textvariable=self.feedback,font=("Segoe UI",12,"bold"),wraplength=950).pack(pady=7)
        self.answer_history = tk.Listbox(page,height=1,font=("Segoe UI",11),exportselection=False)
        self.answer_history.pack(fill="x",padx=80,pady=4)
        self.confirm_frame = ttk.Frame(page)
        self.confirm_text = tk.StringVar()
        ttk.Label(self.confirm_frame,textvariable=self.confirm_text,wraplength=900).pack()
        self.button(self.confirm_frame,"confirm",self.confirm_voice).pack(side="left",padx=8)
        self.button(self.confirm_frame,"discard",self.discard_voice).pack(side="left")
        bottom = ttk.Frame(page)
        self.game_bottom = bottom
        bottom.pack(side="bottom",pady=8,before=page.winfo_children()[0])
        self.next_button = self.button(bottom,"next_round",self.advance)
        self.next_button.pack(side="left",padx=6)
        self.button(bottom,"abort",self.abort).pack(side="left",padx=6)
        self.voice_button = None
        if not getattr(self.args,"no_listen",False):
            self.voice_button = self.button(controls,"voice_input",self.voice)
            self.voice_button.pack(side="left",padx=5)

    def build_summary(self):
        page = self.views["summary"]
        self.label(page,"summary",style="Heading.TLabel").pack(pady=20)
        self.summary_text = tk.StringVar()
        ttk.Label(page,textvariable=self.summary_text,font=("Segoe UI",17,"bold")).pack(pady=10)
        self.summary_table = ttk.Treeview(page,columns=("round","object","result","points"),show="headings",height=11)
        for col in ("round","object","result","points"):
            self.summary_table.column(col,width=180,anchor="center")
        self.summary_table.pack(fill="both",expand=True,padx=50,pady=15)
        self.button(page,"again",self.back_to_setup).pack(pady=15)

    def retranslate(self):
        self.window.title(self.t("title"))
        for widget,key in self.static_text:
            widget.configure(text=self.t(key))
        for var,key,values in self.messages.values():
            var.set(self.t(key,**values))
        index = self.mode_box.current()
        self.mode_box.configure(values=[self.t("memory"),self.t("classic")])
        self.mode_box.current(max(0,index))
        self.tree.heading("object",text=self.t("object"))
        self.tree.heading("status",text=self.t("evidence"))
        for col,key in [("round","rounds"),("object","object"),("result","result"),("points","points")]:
            self.summary_table.heading(col,text=self.t(key))
        key = {"demo":"demo","simulator":"simulator","nico":"nico"}.get(self.args.mode)
        self.badge.configure(text=self.t(key) if key else "")
        self.update_rules()
        self.populate_objects()
        self.render_summary()
        self.refresh()

    def show(self,phase):
        for frame in self.views.values():
            frame.grid_remove()
        self.views[phase].grid(row=0,column=0,sticky="nsew")
        self.phase = phase
        self.notice.set("")
        self.messages.pop(str(self.notice),None)
        self.refresh()

    def update_rules(self):
        rules = RULES[self.difficulty_var.get()]
        self.rules_text.set(self.t("rules",attempts=rules.attempts,study=rules.study_seconds,points=rules.base_points))

    def change_rules(self):
        self.timeout_var.set(str(RULES[self.difficulty_var.get()].answer_seconds))
        self.update_rules()

    def change_language(self):
        language = self.language_var.get()
        if language == self.language:
            return
        self.robot.speech.cancel()
        self.cancel_voice()
        self.language = language
        self.robot.speech.language = language
        effects = self.engine.set_language(language,time.monotonic())
        self.retranslate()
        self.apply(effects)

    def post(self,event):
        while not self.closed:
            try:
                self.events.put(event,timeout=0.1)
                return
            except queue.Full:
                pass

    def error(self,key,error):
        if key in {"robot_error","bridge_error"}:
            self.hardware_errors.add(key)
            self.refresh()
        self.message(self.notice,key)
        self.log.write(self.engine,key,error=str(error))

    def load_model(self):
        if self.model_loading or self.args.mode == "demo":
            return
        self.model_loading = True
        self.message(self.camera_status,"model_loading")
        def work():
            try:
                from .scene import GroundingDetector
                model = GroundingDetector(self.config["detector_directory"],self.catalog,
                    self.config.get("detection_threshold",0.30),self.config.get("text_threshold",0.25),
                    self.config["clip_directory"],self.config.get("verification_thresholds"))
                self.post(("model_ready",model))
            except Exception as error:
                self.post(("model_error",str(error)))
        threading.Thread(target=work,daemon=True).start()
        self.refresh()

    def preview_frame(self,frame):
        with self.preview_lock:
            self.preview = frame.image
        if self.bridge:
            self.bridge.frame(frame.image)

    def toggle_camera(self):
        if self.args.mode == "demo":
            return
        if self.camera is not None:
            self.stop_camera(clear=True)
            return
        source = self.source_var.get().strip()
        if not source:
            self.message(self.notice,"camera_required")
            return
        self.stop_camera(clear=True)
        from .scene_camera import SceneCamera
        self.camera_generation += 1
        self.camera = SceneCamera(self.model,int(source) if source.isdigit() else source,
                                  self.config.get("width",640),self.config.get("height",480),
                                  self.preview_frame,self.post,self.camera_generation)
        self.camera.start()
        self.message(self.camera_status,"camera_opening")
        self.refresh()

    def stop_camera(self,clear=False):
        self.camera_generation += 1
        self.request_id += 1
        self.scan_busy = False
        self.scan_progress.stop()
        if self.camera is not None:
            self.camera.stop()
            self.camera = None
        with self.preview_lock:
            self.preview = None
        self.scan_image = None
        if clear:
            self.selection.clear()
            self.populate_objects()
            self.camera_canvas.delete("all")
        self.message(self.camera_status,"camera_off")
        self.refresh()

    def scan(self):
        if self.phase != "setup" or self.scan_busy:
            return
        if self.args.mode == "demo":
            self.make_demo()
            return
        if self.camera is None:
            self.message(self.notice,"camera_required")
            return
        try:
            frame = self.camera.request(self.request_id+1)
        except (ValueError,queue.Full) as error:
            self.error("fresh_error",error)
            return
        self.request_id += 1
        self.selection.clear()
        self.populate_objects()
        self.scan_image = frame.image
        self.notice.set("")
        self.messages.pop(str(self.notice),None)
        self.scan_busy = True
        self.scan_started = time.monotonic()
        self.scan_progress.start(60)
        self.refresh()

    def accept_scene(self,snapshot,seconds=0):
        self.selection.update(snapshot)
        self.scan_image = None
        self.scan_busy = False
        self.scan_progress.stop()
        self.populate_objects()
        self.message(self.camera_status,"found",count=len(snapshot.detections),seconds=seconds)
        if not snapshot.detections:
            self.message(self.notice,"empty")
        self.log.write(self.engine,"scene_scan",snapshot_id=snapshot.id,objects=len(snapshot.detections),seconds=seconds)
        if self.bridge:
            self.bridge.publish("detections",[dict(id=d.id,class_id=d.class_id,box=d.box,score=d.score) for d in snapshot.detections])
        self.refresh()

    def populate_objects(self):
        selected = self.selection.selected_id
        self.tree.delete(*self.tree.get_children())
        if self.selection.snapshot:
            for number,d in enumerate(self.selection.snapshot.detections,1):
                card = self.catalog.cards[d.class_id]
                self.tree.insert("","end",iid=d.id,values=(f"{number}. {card.names[self.language]}",self.t(card.recognition_status)))
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.selected_label()
        else:
            self.message(self.selected_text,"choose")

    def selected_label(self):
        detection = self.selection.current(time.monotonic())
        if detection:
            number = next(i for i,d in enumerate(self.selection.snapshot.detections,1) if d.id == detection.id)
            self.message(self.selected_text,"selection",number=number,name=self.catalog.cards[detection.class_id].names[self.language])

    def choose_row(self,event=None):
        if self.phase != "setup" or self.scan_busy:
            return
        rows = self.tree.selection()
        if rows:
            try:
                self.selection.select(rows[0],time.monotonic())
                self.selected_label()
            except ValueError:
                self.message(self.notice,"expired")

    def click_box(self,event):
        if self.phase != "setup" or self.scan_busy or not self.selection.snapshot:
            return
        transform = getattr(self,"camera_transform",None)
        if not transform:
            return
        scale,x,y = transform
        try:
            d = self.selection.select_at((event.x-x)/scale,(event.y-y)/scale,time.monotonic())
            if d:
                self.tree.selection_set(d.id)
                self.selected_label()
        except ValueError:
            self.message(self.notice,"expired")

    def make_demo(self):
        import numpy as np
        image = np.full((480,800,3),225,dtype=np.uint8)
        ids = [getattr(self.args,"object","mug"),"phone","book","bottle","ball"]
        ids = list(dict.fromkeys(i for i in ids if i in self.catalog.cards))
        detections = []
        for i,key in enumerate(ids):
            x = 25+i*155
            image[100:340,x:x+125] = [(60+35*i)%220,130,(180-20*i)%220]
            detections.append(Detection(f"demo{self.request_id}:{i}",key,1.0,(x,100,x+125,340)))
        self.request_id += 1
        self.accept_scene(SceneSnapshot(self.request_id,image,time.monotonic(),tuple(detections)))
        self.model = "demo"

    def start_session(self):
        snapshot = self.selection.snapshot
        if not snapshot or not 0 <= time.monotonic()-snapshot.captured_at <= self.selection.max_age:
            self.message(self.notice,"need_snapshot")
            return
        mode = "memory" if self.mode_box.current() == 0 else "classic"
        try:
            self.session = GameSession(snapshot.detections,int(self.rounds_var.get()),self.difficulty_var.get(),mode,
                                       self.selection.selected_id)
        except ValueError:
            self.message(self.notice,"need_objects")
            return
        self.session_snapshot = snapshot
        self.stop_camera(clear=False)
        self.robot.speech.cancel()
        self.cancel_voice()
        self.prepare_round()

    def prepare_round(self):
        self.clue_label.configure(bg="#eef5fa")
        self.feedback.set("")
        self.messages.pop(str(self.feedback),None)
        self.answer_history.delete(0,"end")
        self.entry.configure(state="normal")
        self.entry.delete(0,"end")
        self.question_started = None
        self.discard_voice()
        if self.session.mode == "memory":
            self.study_deadline = time.monotonic()+self.session.study_seconds
            self.show("study")
        else:
            self.begin_round()

    def begin_round(self):
        target = self.session.next()
        if target is None:
            return
        self.engine.configure(difficulty=self.session.difficulty,answer_timeout=int(self.timeout_var.get()),
                              max_attempts=self.session.rules.attempts)
        self.show("game")
        self.apply(self.engine.start(time.monotonic()))
        self.robot_action("gesture","ready")
        self.apply(self.engine.accepted(target.class_id,self.engine.round_id,time.monotonic()))
        self.log.write(self.engine,"round_start",instance_id=target.id,language=self.language,difficulty=self.session.difficulty)

    def robot_action(self,name,*args):
        try:
            getattr(self.robot,name)(*args)
        except Exception as error:
            self.error("robot_error",error)

    def apply(self,effects):
        for effect in effects:
            if effect.kind == "ready" and self.question_started is None and self.engine.state == State.WAITING_ANSWER:
                self.question_started = time.monotonic()
            elif effect.kind in {"message","speak"}:
                self.clue.set(effect.value)
                if effect.kind == "speak":
                    self.robot.speak(effect.value,lambda error,r=effect.round_id,a=effect.action_id:self.post(("speech_done",r,a,error)))
            elif effect.kind == "result":
                self.record(effect.value == "won")
                if effect.value == "won":
                    self.robot_action("gesture","success")
            elif effect.kind == "cancel_actions":
                self.robot_action("stop")
                self.cancel_voice()
        if self.bridge:
            self.bridge.publish("round",dict(round_id=self.engine.round_id,state=self.engine.state.value,language=self.language))
        self.refresh()

    def record(self,won):
        if not self.session:
            return
        result = self.session.record(self.engine.round_id,won,self.engine.wrong_answers,self.engine.extra_hints,
                                     time.monotonic()-(self.question_started or time.monotonic()))
        if result:
            self.message(self.feedback,"correct",points=result["points"]) if won else self.message(self.feedback,"lost")
            self.clue_label.configure(bg="#e4f3e9" if won else "#fbeaea")
            self.log.write(self.engine,"round_result",**result)

    def answer(self,text=None):
        if self.phase != "game" or self.engine.state != State.WAITING_ANSWER:
            return
        value = self.entry.get() if text is None else text
        self.cancel_voice()
        self.entry.delete(0,"end")
        previous = self.engine.attempts
        effects = self.engine.answer(value,self.engine.round_id,time.monotonic())
        self.apply(effects)
        command = normalize(value)
        if any(e.kind == "result" for e in effects):
            pass
        elif self.engine.attempts > previous:
            self.message(self.feedback,"extra_hint") if command in COMMANDS["next"] else self.message(self.feedback,"wrong",left=self.engine.max_attempts-self.engine.attempts)
        elif command in COMMANDS["repeat"]:
            self.message(self.feedback,"repeated")
        elif effects:
            self.message(self.feedback,"ambiguous")
        if text is None:
            self.answer_history.insert("end",value[:80])
        self.refresh()

    def advance(self):
        if not self.session or self.engine.state not in {State.WON,State.LOST,State.CANCELLED}:
            return
        if self.session.complete:
            self.show("summary")
            self.render_summary()
        else:
            self.clue_label.configure(bg="#eef5fa")
            self.prepare_round()

    def abort(self):
        if self.phase not in {"study","game"}:
            return
        self.apply(self.engine.cancel())
        self.session.aborted = True
        self.show("summary")
        self.render_summary()

    def render_summary(self):
        if not self.session:
            return
        self.summary_text.set(self.t("summary_score",score=self.session.score,wins=sum(r["won"] for r in self.session.results),total=len(self.session.results)))
        self.summary_table.delete(*self.summary_table.get_children())
        for i,row in enumerate(self.session.results,1):
            self.summary_table.insert("","end",values=(i,self.catalog.cards[row["object_id"]].names[self.language],self.t("win" if row["won"] else "loss"),row["points"]))
        if self.session.aborted:
            self.message(self.notice,"summary_aborted")

    def back_to_setup(self):
        self.apply(self.engine.cancel())
        self.session = None
        self.session_snapshot = None
        self.show("setup")

    def toggle_audio(self):
        self.robot.speech.enabled = self.audio_var.get()
        if not self.audio_var.get():
            self.robot.speech.cancel()
            if self.engine.state == State.SPEAKING:
                self.apply(self.engine.speech_done(self.engine.round_id,self.engine.action_id,time.monotonic()))

    def test_voice(self):
        if self.phase != "setup":
            return
        self.robot.speech.cancel()
        self.audio_var.set(True)
        self.robot.speech.enabled = True
        token = self.robot.speech.generation
        self.robot.speak(self.t("voice_text"),lambda error:self.post(("voice_test",token,error)))

    def voice(self):
        if (self.voice_button is None or self.listener
                or self.phase != "game" or self.engine.state != State.WAITING_ANSWER):
            return
        self.discard_voice()
        try:
            model = self.config.get("whisper_model", ROOT/"assets/robot/whisper-small")
            self.listener = OfflineListener(model, self.config.get("microphone"))
        except Exception as error:
            self.voice_failed(error)
            return
        now = time.monotonic()
        self.voice_deadline = now + VOICE_STARTUP_TIMEOUT
        if self.engine.deadline is not None:
            self.voice_round_remaining = max(0, self.engine.deadline - now)
            self.engine.deadline = None
        self.message(self.feedback,"voice_loading")
        self.refresh()

    def voice_failed(self, error):
        self.cancel_voice()
        self.message(self.feedback,"voice_error")
        self.log.write(self.engine,"voice_error",error=str(error))
        self.refresh()

    def poll_voice(self, now):
        if not self.listener:
            return
        if self.phase != "game" or self.engine.state != State.WAITING_ANSWER:
            self.cancel_voice()
            return
        if now >= self.voice_deadline:
            self.voice_failed("No speech recognized before the microphone timed out" if self.listener.ready
                              else "The microphone was not ready before the startup timeout")
            return
        for event in self.listener.poll():
            if event[0] == "listener_ready":
                self.voice_deadline = now + VOICE_ANSWER_TIMEOUT
                self.listener.set_context(("game", self.engine.round_id), self.language, True)
                self.message(self.feedback,"listening")
            elif event[0] == "listener_error":
                self.voice_failed(event[1])
                break
            elif event[0] == "heard":
                self.cancel_voice()
                self.voice_candidate = (self.engine.round_id, self.engine.attempts, event[2])
                self.message(self.confirm_text,"voice_confirm",text=event[2])
                self.answer_history.pack_forget()
                self.confirm_frame.pack(side="bottom",pady=5,after=self.game_bottom)
                self.refresh()
                break

    def cancel_voice(self):
        if self.listener:
            self.listener.stop()
            self.listener = None
            self.feedback.set("")
            self.messages.pop(str(self.feedback),None)
        self.voice_deadline = None
        if self.voice_round_remaining is not None:
            if self.engine.state == State.WAITING_ANSWER and self.engine.deadline is None:
                self.engine.deadline = time.monotonic() + self.voice_round_remaining
            self.voice_round_remaining = None
        self.discard_voice()

    def discard_voice(self):
        self.voice_candidate = None
        if hasattr(self,"confirm_frame"):
            self.confirm_frame.pack_forget()
            self.answer_history.pack(fill="x",padx=80,pady=4,before=self.game_bottom)

    def confirm_voice(self):
        candidate = self.voice_candidate
        self.discard_voice()
        if candidate and candidate[0] == self.engine.round_id and candidate[1] == self.engine.attempts and self.engine.state == State.WAITING_ANSWER:
            self.entry.delete(0,"end")
            self.entry.insert(0,voice_answer(candidate[2], self.catalog, self.language) or candidate[2])
            self.answer()

    def refresh(self):
        if not hasattr(self,"start_button") or self.closed:
            return
        self.hardware_status.set(" · ".join(self.t(key) for key in sorted(self.hardware_errors)))
        if self.hardware_errors and not self.hardware_label.winfo_manager():
            self.hardware_label.pack(fill="x",padx=15,before=self.container)
        self.image_kind.set(self.t("snapshot" if self.selection.snapshot or self.scan_busy else "live") if self.selection.snapshot or self.camera else self.t("camera_off"))
        ready = self.engine.state == State.WAITING_ANSWER and self.phase == "game"
        for button in (self.answer_button,self.repeat_button,self.hint_button,self.giveup_button):
            button.configure(state="normal" if ready else "disabled")
        self.entry.configure(state="normal" if ready else "disabled")
        if self.voice_button:
            self.voice_button.configure(state="normal" if ready and not self.listener else "disabled")
        done = self.engine.state in {State.WON,State.LOST,State.CANCELLED}
        self.next_button.configure(state="normal" if done and self.session else "disabled",text=self.t("finish" if self.session and self.session.complete else "next_round"))
        self.camera_button.configure(state="normal" if self.model and not self.args.mode == "demo" else "disabled",text=self.t("disconnect" if self.camera else "connect"))
        self.scan_button.configure(state="normal" if (self.camera or self.args.mode == "demo") and not self.scan_busy else "disabled")
        valid = self.selection.snapshot is not None and 0 <= time.monotonic()-self.selection.snapshot.captured_at <= self.selection.max_age
        self.start_button.configure(state="normal" if valid and not self.scan_busy else "disabled")
        self.reload_button.configure(state="normal" if not self.model_loading and self.model is None and self.args.mode != "demo" else "disabled")
        if self.session:
            self.round_text.set(self.t("round_status",current=self.session.started,total=self.session.rounds,score=self.session.score))
        self.game_status.set(self.t("speaking") if self.engine.state == State.SPEAKING else self.t("attempts",left=max(0,self.engine.max_attempts-self.engine.attempts),total=self.engine.max_attempts,hint=self.engine.hint_index+1))
        self.face.delete("all")
        self.face.create_rectangle(30,4,160,60,fill="#dcebf3",outline="#335b72",width=2)
        self.face.create_oval(54,15,73,34,fill="#173b52")
        self.face.create_oval(118,15,137,34,fill="#173b52")
        if self.engine.state == State.SPEAKING:
            self.face.create_oval(85,42,106,54,fill="#335b72")
        else:
            self.face.create_line(72,50,118,50,fill="#335b72",width=3)

    def render_canvas(self,canvas,image,detections=(),private=True):
        from PIL import Image,ImageDraw,ImageFont,ImageTk
        width,height = max(10,canvas.winfo_width()),max(10,canvas.winfo_height())
        key = (id(image),width,height,self.language,self.selection.selected_id if private else None)
        if getattr(canvas,"_render_key",None) == key:
            return
        canvas._render_key = key
        h,w = image.shape[:2]
        scale = min(width/w,height/h)
        size = (max(1,round(w*scale)),max(1,round(h*scale)))
        offset = ((width-size[0])//2,(height-size[1])//2)
        picture = Image.fromarray(image[:,:,::-1]).resize(size)
        draw = ImageDraw.Draw(picture)
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf",16)
        except OSError:
            try:
                font = ImageFont.truetype("DejaVuSans.ttf",16)
            except OSError:
                font = ImageFont.load_default()
        for number,d in enumerate(detections,1):
            box = tuple(round(v*scale) for v in d.box)
            selected = private and d.id == self.selection.selected_id
            color = "#69ef9b" if selected else "#ffc34a"
            draw.rectangle(box,outline=color,width=3)
            label = f"{number}. {self.catalog.cards[d.class_id].names[self.language]}" if private else str(number)
            draw.text((box[0]+3,max(0,box[1]-22)),label,font=font,fill=color,stroke_width=1,stroke_fill="#14222d")
        photo = ImageTk.PhotoImage(picture)
        canvas.delete("all")
        canvas.create_image(*offset,anchor="nw",image=photo)
        canvas._photo = photo
        if canvas is self.camera_canvas:
            self.camera_transform = (scale,*offset)

    def handle(self,event):
        kind = event[0]
        if kind == "model_ready":
            self.model_loading = False
            self.model = event[1]
            self.message(self.camera_status,"model_ready")
            self.notice.set("")
            self.messages.pop(str(self.notice),None)
            self.log.write(self.engine,"model_ready",classes=len(self.catalog.cards))
            if self.args.mode != "nico" or getattr(self.args,"camera",None) is not None:
                if self.phase == "setup" and self.camera is None:
                    self.toggle_camera()
        elif kind == "model_error":
            self.model_loading = False
            self.message(self.camera_status,"model_error")
            self.error("model_error",event[1])
        elif kind.startswith("scene_"):
            if event[1] != self.camera_generation:
                return
            if kind == "scene_ready" and event[2].id == self.request_id:
                self.accept_scene(event[2],event[3])
            elif kind == "scene_camera_ready" and not self.scan_busy:
                self.message(self.camera_status,"camera_live")
                self.notice.set("")
                self.messages.pop(str(self.notice),None)
            elif kind == "scene_camera_error":
                self.stop_camera(clear=True)
                self.error("camera_error",event[2])
            elif kind == "scene_scan_error" and event[2] == self.request_id:
                self.scan_busy = False
                self.scan_image = None
                self.scan_progress.stop()
                self.message(self.camera_status,"camera_live")
                self.error("scan_error",event[3])
        elif kind == "speech_done":
            effects = self.engine.speech_done(event[1],event[2],time.monotonic())
            self.apply(effects)
            if effects:
                if self.question_started is None and self.engine.state == State.WAITING_ANSWER:
                    self.question_started = time.monotonic()
                if event[3]:
                    self.message(self.notice,"audio_error")
                    self.log.write(self.engine,"speech_error",error=event[3])
                if self.engine.state == State.WAITING_ANSWER:
                    self.entry.focus_set()
        elif kind == "voice_test":
            if event[1] == self.robot.speech.generation:
                self.message(self.notice,"audio_error" if event[2] else "voice_ok")
        self.refresh()

    def poll(self):
        if self.closed:
            return
        try:
            while True:
                self.handle(self.events.get_nowait())
        except queue.Empty:
            pass
        now = time.monotonic()
        if self.phase == "study":
            remaining = max(0,int(self.study_deadline-now+0.999))
            self.study_timer.set(self.t("study_timer",seconds=remaining))
            snap = self.session_snapshot
            self.render_canvas(self.study_canvas,snap.image,snap.detections,private=False)
            if now >= self.study_deadline:
                self.begin_round()
        elif self.phase == "game":
            before = self.engine.state
            self.apply(self.engine.tick(now))
            if before == State.WAITING_ANSWER and self.engine.state == State.CANCELLED:
                self.record(False)
                self.message(self.feedback,"timeout")
            self.poll_voice(now)
            if self.engine.deadline is not None:
                seconds = max(0,self.engine.deadline-now)
                self.timer_var.set(self.t("timer",seconds=int(seconds+0.999)))
                self.timer_bar["value"] = 100*seconds/self.engine.answer_timeout
            else:
                self.timer_var.set("")
                self.timer_bar["value"] = 0
        else:
            if self.scan_busy:
                self.message(self.camera_status,"scanning",seconds=int(now-self.scan_started))
            snap = self.selection.snapshot
            with self.preview_lock:
                image = self.preview
            image = snap.image if snap else self.scan_image if self.scan_image is not None else image
            if image is not None and self.phase == "setup":
                self.render_canvas(self.camera_canvas,image,snap.detections if snap else ())
            if snap and now-snap.captured_at > self.selection.max_age:
                self.start_button.configure(state="disabled")
        if self.bridge:
            if now-getattr(self,"bridge_heartbeat",0) >= 1:
                self.bridge.publish("round",dict(round_id=self.engine.round_id,state=self.engine.state.value,language=self.language))
                self.bridge_heartbeat = now
            command = self.bridge.answer(self.engine.round_id)
            if command is not None:
                self.answer(command)
        self.poll_id = self.window.after(90,self.poll)

    def close(self):
        if self.closed:
            return
        self.apply(self.engine.stop())
        self.closed = True
        if self.camera:
            self.camera.stop()
        self.robot_action("close")
        if hasattr(self,"poll_id"):
            self.window.after_cancel(self.poll_id)
        self.log.file.close()
        self.window.destroy()
