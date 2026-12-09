"""Embedded interactive 3-D URDF skeleton, rendered on Tk Canvas (no GL window)."""
import math
from pathlib import Path
from itertools import product
import numpy as np
from .embodiment import PRESETS,LED_BITMAPS


def urdf_angles(pose):
    # Coordinate conversion from drawthispicture/simulator.py (MIT).
    result = {}
    for key,original in pose.items():
        value = original
        if key in {"l_shoulder_z","head_y","l_wrist_z","l_wrist_x"}:
            value = -value
        if key in {"l_wrist_z","r_wrist_z"}:
            value /= 2
        if key == "r_wrist_x":
            value *= -30/180 if value >= 0 else -50/180
        if key == "l_wrist_x":
            value *= -50/180 if value >= 0 else -30/180
        if key in {"r_indexfinger_x","r_middlefingers_x"}:
            value = -(value+180)/2
        if key in {"l_indexfinger_x","l_middlefingers_x"}:
            value = (value+180)/2
        if key in {"r_thumb_x","l_thumb_x"}:
            value = value/4-135
        if key == "r_thumb_z":
            value = -value/4-195
        if key == "l_thumb_z":
            value = value/4-175
        result[key] = math.radians(value)
    return result


class SkeletonModel:
    def __init__(self,path):
        from yourdfpy import URDF
        self.urdf = URDF.load(str(path),load_meshes=False)
        self.boxes = []
        self.visuals = []
        import trimesh
        # Mesh bounding edges retain actual link dimensions and terminal-link orientation.
        for link in self.urdf.robot.links:
            for visual in link.visuals:
                mesh = visual.geometry.mesh if visual.geometry is not None else None
                if mesh is None:
                    continue
                file = Path(path).parent/mesh.filename
                if not file.is_file():
                    continue
                geometry = trimesh.load_mesh(str(file),process=False)
                vertices=np.asarray(geometry.vertices)
                extent=np.maximum(vertices.max(axis=0)-vertices.min(axis=0),1e-6)
                _,indices=np.unique(np.round((vertices-vertices.min(axis=0))/extent*5),axis=0,return_index=True)
                hull=trimesh.points.PointCloud(vertices[indices]).convex_hull
                triangles=np.asarray(hull.triangles).copy()
                if mesh.scale is not None: triangles*=np.asarray(mesh.scale)
                visual_origin=visual.origin if visual.origin is not None else np.eye(4)
                shape=triangles.shape
                triangles=(np.c_[triangles.reshape(-1,3),np.ones(triangles.size//3)]@visual_origin.T)[:,:3].reshape(shape)
                self.visuals.append((link.name,triangles))
                corners = np.array(list(product(*zip(*geometry.bounds))))
                if mesh.scale is not None:
                    corners *= np.asarray(mesh.scale)
                origin = visual.origin if visual.origin is not None else np.eye(4)
                corners = np.c_[corners,np.ones(8)]@origin.T
                edges = [(a,b) for a in range(8) for b in range(a+1,8) if (a^b) in (1,2,4)]
                self.boxes.append((link.name,corners,edges))

    def segments(self,pose):
        config = {key:value for key,value in urdf_angles(pose).items() if key in self.urdf.actuated_joint_names}
        self.urdf.update_cfg(config)
        segments = []
        for joint in self.urdf.robot.joints:
            a = self.urdf.get_transform(joint.parent)[:3,3]
            b = self.urdf.get_transform(joint.child)[:3,3]
            segments.append((joint.name,a.copy(),b.copy()))
        for name,corners,edges in self.boxes:
            points = corners@self.urdf.get_transform(name).T
            for a,b in edges:
                segments.append(("mesh:"+name,points[a,:3].copy(),points[b,:3].copy()))
        return segments

    def surfaces(self):
        result=[]
        for name,triangles in self.visuals:
            shape=triangles.shape
            points=(np.c_[triangles.reshape(-1,3),np.ones(triangles.size//3)]@self.urdf.get_transform(name).T)[:,:3].reshape(shape)
            for triangle in points:
                result.append((name,triangle))
        return result


class SkeletonView:
    def __init__(self,canvas):
        self.canvas = canvas
        self.model = None
        self.yaw = .35
        self.tilt = .12
        self.zoom = 1.
        self.origin = None
        canvas.bind("<ButtonPress-1>",self.begin_drag)
        canvas.bind("<B1-Motion>",self.drag)
        canvas.bind("<MouseWheel>",lambda e:self.scale(1.1 if e.delta>0 else .9))
        canvas.bind("<Button-4>",lambda e:self.scale(1.1))
        canvas.bind("<Button-5>",lambda e:self.scale(.9))

    def begin_drag(self,event):
        self.origin = (event.x,event.y,self.yaw,self.tilt)

    def drag(self,event):
        if self.origin:
            x,y,yaw,tilt = self.origin
            self.yaw = yaw+(event.x-x)*.01
            self.tilt = max(-1.,min(1.,tilt+(event.y-y)*.005))

    def scale(self,factor):
        self.zoom = max(.5,min(2.,self.zoom*factor))

    def render(self,pose,emotion="neutral"):
        canvas = self.canvas
        w,h = max(100,canvas.winfo_width()),max(100,canvas.winfo_height())
        key=(id(self.model),tuple(sorted((k,round(v,1)) for k,v in pose.items())),emotion,w,h,round(self.yaw,3),round(self.tilt,3),self.zoom)
        if getattr(self,"render_key",None)==key:return
        self.render_key=key
        canvas.delete("all")
        if self.model is None:
            return
        segments = self.model.segments(pose)
        if not segments:
            return
        c,s = math.cos(self.yaw),math.sin(self.yaw)
        ct,st = math.cos(self.tilt),math.sin(self.tilt)
        rotation = np.array([[s,c,0],[-c*st,s*st,ct],[c*ct,-s*ct,st]])
        points = np.array([p for _,a,b in segments for p in (a,b)])
        transformed = points@rotation.T
        center = (transformed.min(axis=0)+transformed.max(axis=0))/2
        span = np.maximum(transformed.max(axis=0)-transformed.min(axis=0),.25)
        scale = min((w-35)/max(span[0],.65),(h-95)/max(span[1],.65))*self.zoom
        def project(point):
            p = point@rotation.T-center
            return (w/2+p[0]*scale,(h-55)/2-p[1]*scale)
        surfaces=self.model.surfaces()
        for name,triangle in sorted(surfaces,key=lambda row:float((row[1].mean(axis=0)@rotation.T)[2])):
            normal=np.cross(triangle[1]-triangle[0],triangle[2]-triangle[0])
            length=np.linalg.norm(normal)
            shade=.55+.4*abs(float(normal@np.array([.4,.3,.8])))/max(length,1e-9)
            base=(110,185,221) if "left" in name else (226,176,112) if "right" in name else (195,215,225)
            color="#"+"".join(f"{min(255,round(c*shade)):02x}" for c in base)
            coords=[v for point in triangle for v in project(point)]
            canvas.create_polygon(*coords,fill=color,outline=color)
        for name,a,b in sorted(segments,key=lambda row:float(((row[1]+row[2])/2@rotation.T)[2])):
            if name.startswith("mesh:"):continue
            ax,ay = project(a); bx,by = project(b)
            color = "#69c5ef" if name.startswith("l_") else "#f4bb70" if name.startswith("r_") else "#c5dae7"
            if np.linalg.norm(a-b)>1e-5:
                canvas.create_line(ax,ay,bx,by,fill=color,width=4 if "finger" not in name else 2)
            canvas.create_oval(bx-3,by-3,bx+3,by+3,fill=color,outline="")
        # Exact LED bitmap simulation from the upstream protocol, not a fake motor sensor.
        code = LED_BITMAPS[PRESETS.index(emotion if emotion in PRESETS else "neutral")]
        cell = min(10,(w-20)/16)
        ox,oy = (w-16*cell)/2,h-8*cell-6
        for row in range(8):
            for col in range(16):
                halfbyte = col*2+(1 if row<4 else 0)
                lit = int(code[halfbyte],16) & (1<<(row%4))
                x,y = ox+col*cell,oy+row*cell
                canvas.create_rectangle(x,y,x+cell-1,y+cell-1,fill="#f36e6e" if lit else "#253d4a",outline="")

