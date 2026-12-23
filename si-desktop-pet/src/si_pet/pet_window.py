import math
import sys
import time
from collections import deque
from PySide6.QtCore import Qt,QPoint,QTimer,QRectF,QRect
from PySide6.QtGui import QPainter,QColor,QPen,QCursor,QRegion,QPolygonF,QActionGroup
from PySide6.QtWidgets import QWidget,QLabel,QMenu,QApplication
from .bond import SNACKS
from .companion import CONTACT_OPTIONS
from .controller import MOVE_FREQUENCY_OPTIONS
from .pet_fx import PetFxEngine
from .theme import menu_stylesheet
from . import native

_USE_REGION_MASK = not (sys.platform == 'win32' or native.MACOS)

def request_exit():
    app=QApplication.instance()
    app.setProperty('si_quitting',True)
    app.quit()

class Bubble(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.ToolTip|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint|Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if native.MACOS:
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow,True)
        self.avatar=QLabel(self);self.avatar.setFixedSize(40,40);self.avatar.hide()
        self.text=QLabel(self);self.text.setWordWrap(True)
        self.text.setStyleSheet('color:#161616;background:transparent;font:13px "PingFang SC","Hiragino Sans GB","Microsoft YaHei UI","Segoe UI";')
        self.resize(324,104)
        self._fade=1.0;self._base_opacity=1.0;self._speaking_level=0.0
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.hide)
        self._fade_timer=QTimer(self);self._fade_timer.timeout.connect(self._step_fade)
    def set_speaking_level(self,level):
        val=max(0.0,min(1.0,float(level)))
        if abs(val-self._speaking_level)>0.02 or (val==0.0 and self._speaking_level!=0.0):
            self._speaking_level=val
            if self.isVisible():self.update()
    def _step_fade(self):
        self._fade=min(1.0,self._fade+0.14)
        super().setWindowOpacity(self._base_opacity*self._fade)
        if self._fade>=1.0:self._fade_timer.stop()
    def setWindowOpacity(self,opacity):
        self._base_opacity=float(opacity)
        super().setWindowOpacity(self._base_opacity*self._fade)
    @staticmethod
    def _mood_for(pet, display_text):
        st=getattr(pet.ctrl,'state','idle')
        act=getattr(pet.ctrl,'action','idle')
        if st=='sleeping' or act=='sleep':return 'sleepy'
        if st=='failed' or act=='failed':return 'troubled'
        if st=='review' or act=='review':return 'thinking'
        if any(w in display_text for w in ('点心','尝','茶','勉为其难')) or time.monotonic()-getattr(pet.ctrl,'last_feed',0)<3.0:
            return 'blush'
        if st in ('waving','jumping','running') or act in ('wave','jump','special'):
            return 'happy'
        return 'neutral'
    def speak(self,text,pet,mood_override=None,hold_ms=None):
        from .speech_sfx import clean_bubble_text
        self.text.setStyleSheet('color:#f2f4f8;background:transparent;font:13px "PingFang SC","Hiragino Sans GB","Microsoft YaHei UI","Segoe UI";')
        display_text=clean_bubble_text(text) or text
        mood=mood_override if mood_override in ('neutral','happy','blush','thinking','sleepy','troubled') else self._mood_for(pet,display_text)
        dpr=max(1.0,float(self.devicePixelRatioF()))
        pix=pet.ctrl.sprites.portrait(mood,40,dpr) if hasattr(pet.ctrl.sprites,'portrait') else None
        has_av=pix is not None and not pix.isNull()
        if has_av:
            self.avatar.setPixmap(pix);self.avatar.move(14,12);self.avatar.show()
            tx,tw=62,248
        else:
            self.avatar.hide();tx,tw=20,270
        self.text.setText(display_text);self.text.setFixedWidth(tw);self.text.adjustSize()
        body_h=max(62 if has_av else 36,self.text.height()+28)
        self.resize(tx+tw+18,body_h+10)
        self.text.move(tx,14 if not has_av or self.text.height()>24 else 22)
        was_visible=self.isVisible()
        self._fade=1.0 if was_visible else 0.50;self._base_opacity=pet.windowOpacity()
        super().setWindowOpacity(self._base_opacity*self._fade)
        duration=int(hold_ms) if hold_ms is not None else max(4800,min(13500,2600+len(display_text)*125))
        self.follow(pet);self.show();self.raise_();self.timer.start(duration)
        if not was_visible:self._fade_timer.start(22)
    def paintEvent(self,event):
        from .theme import theme_colors
        c=theme_colors()
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w,h=float(self.width()),float(self.height())
        bh=h-9.0
        # Authentic in-game Endfield HUD notification card:
        # Frosted dark charcoal glass plate, 1px subtle light rim, 3px left #FFDE00 yellow bar,
        # and signature 45-deg orange diamond pip at top-right!
        body=QRectF(1.0,1.0,w-2.0,bh-1.0)
        p.setPen(QPen(QColor(255,255,255,64),1.0));p.setBrush(QColor(34,37,42,240))
        p.drawRoundedRect(body,4.0,4.0)
        # Left Industrial Yellow vertical indicator bar (no unread dot on message itself)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(c['gold_accent']))
        p.drawRect(QRectF(2.0,10.0,3.0,bh-20.0))
        if self._speaking_level>0.04:
            # Subtle 4-bar Endfield audio-rhythm visualizer while Si is speaking
            t=time.monotonic()*9.0
            bx=w-24.0;by=bh-7.0
            p.setBrush(QColor(c['gold_accent']))
            for idx in range(4):
                amp=max(0.2,min(1.0,self._speaking_level*(0.65+0.45*abs(math.sin(t+idx*1.3)))))
                bar_h=3.0+amp*9.0
                p.drawRoundedRect(QRectF(bx+idx*4.5,by-bar_h,2.8,bar_h),1.0,1.0)
        cx=w/2.0
        tail=QPolygonF([QPointF_safe(cx-6,bh-0.5),QPointF_safe(cx,h-1.0),QPointF_safe(cx+6,bh-0.5)])
        p.setBrush(QColor(34,37,42,240));p.drawPolygon(tail)
        p.setPen(QPen(QColor(255,255,255,64),1.0))
        p.drawLine(QPointF_safe(cx-6,bh),QPointF_safe(cx,h-1.0))
        p.drawLine(QPointF_safe(cx+6,bh),QPointF_safe(cx,h-1.0))
    def follow(self,pet):
        screen=QApplication.screenAt(pet.geometry().center()) or QApplication.primaryScreen()
        g=screen.availableGeometry()
        x=max(g.left()+8,min(g.right()-self.width()-8,pet.x()+(pet.width()-self.width())//2))
        y=max(g.top()+8,pet.y()+round(24*pet.ctrl.store['scale'])-self.height())
        y=min(g.bottom()-self.height()-8,y)
        self.move(x,y)

def QPointF_safe(x,y):
    from PySide6.QtCore import QPointF
    return QPointF(x,y)

class PetWindow(QWidget):
    def __init__(self,ctrl,open_panel):
        super().__init__()
        self.ctrl=ctrl;self.open_panel=open_panel;self.bubble=Bubble();self._frame_key=None
        self._last_tick=time.monotonic();self._press=None;self._drag=False;self._samples=deque(maxlen=12)
        self._size=None;self._flags=None
        self._fullscreen_check_at=0
        self._cur_anim=None;self._prev_anim=None;self._blend_until=0.0
        self.fx=PetFxEngine()
        self.quick_ask_bar=None;self.open_full_chat_fn=None;self.voice_engine=None
        self.setWindowTitle('祀 · 桌面伙伴')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if native.MACOS:
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow,True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.ctrl.speech.connect(lambda text:self.bubble.speak(text,self))
        self.ctrl.changed.connect(self.sync)
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(16)
        self.sync()

    def _sync_geometry(self,scale=None):
        s=float(self.ctrl.store['scale'] if scale is None else scale)
        w,h=round(192*s),round(208*s)
        b=self.ctrl.physics.body
        target=QRect(round(b.x-96*s),round(b.y-202*s),w,h)
        self._size=(w,h)
        if self.geometry()!=target:
            self.setGeometry(target)
        if self.bubble.isVisible():
            self.bubble.follow(self)

    def _apply_region_mask(self,state,index,s,blending,outline,shadow):
        if not _USE_REGION_MASK:return
        region=self.ctrl.sprites.mask(state,index,s)
        if blending and self._prev_anim is not None:
            region=region.united(self.ctrl.sprites.mask(self._prev_anim[0],self._prev_anim[1],s))
        pad=max(4,round(4*s))
        region=region.united(region.translated(0,-pad))
        if state in ('walk-right','walk-left','running-right','running-left'):
            region=region.united(region.translated(-pad,0)).united(region.translated(pad,0))
        if outline:
            for dx,dy in [(-2,0),(2,0),(0,-2),(0,2)]:region=region.united(region.translated(dx,dy))
        if shadow:region=region.united(QRegion(QRect(round(62*s),round(197*s),round(68*s),round(7*s)),QRegion.RegionType.Ellipse))
        self.setMask(region)

    def apply_scale(self,scale=None):
        self._frame_key=None
        if self.ctrl.scenes:self.ctrl.clamp_for_scale()
        s=float(self.ctrl.store['scale'] if scale is None else scale)
        self._sync_geometry(s)
        if _USE_REGION_MASK:
            state,index=self.ctrl.animation()
            outline=self.ctrl.store['outline'] or self.underMouse() and not self.ctrl.store['clickthrough']
            shadow=self.ctrl.store['shadow'] and bool(self.ctrl.physics.body.support)
            self._apply_region_mask(state,index,s,False,outline,shadow)
        self.update()

    def sync(self):
        cfg=self.ctrl.store
        flags=Qt.WindowType.FramelessWindowHint|Qt.WindowType.Tool
        if cfg['topmost'] and not self.ctrl.focus_end:flags|=Qt.WindowType.WindowStaysOnTopHint
        if cfg['clickthrough'] or self.ctrl.focus_end:flags|=Qt.WindowType.WindowTransparentForInput
        if not cfg['manual']:flags|=Qt.WindowType.WindowDoesNotAcceptFocus
        if flags!=self._flags:
            self._flags=flags;visible=self.isVisible();self.setWindowFlags(flags)
            if visible:self.show()
        size=(round(192*cfg['scale']),round(208*cfg['scale']))
        if size!=self._size:
            self._frame_key=None
            # A larger canvas can stick out of the screen even when the old
            # centre was valid. Re-clamp and move+resize atomically around the feet.
            if self.ctrl.scenes:self.ctrl.clamp_for_scale()
            self._sync_geometry(cfg['scale'])
            if _USE_REGION_MASK:
                state,index=self.ctrl.animation()
                outline=cfg['outline'] or self.underMouse() and not cfg['clickthrough']
                shadow=cfg['shadow'] and bool(self.ctrl.physics.body.support)
                self._apply_region_mask(state,index,cfg['scale'],False,outline,shadow)
        self.timer.setInterval(round(1000/cfg['fps']))
        self.setWindowOpacity(.88 if self.ctrl.focus_end or cfg['quiet_mode'] else 1.0)
        self.bubble.setWindowOpacity(self.windowOpacity())
        if self.ctrl.hidden:self._cancel_drag();self.hide();self.bubble.hide()
        self.update()

    def tick(self):
        now=time.monotonic();dt=min(now-self._last_tick,0.2);self._last_tick=now
        if now>=self._fullscreen_check_at:
            self._fullscreen_check_at=now+.5
            monitor=native.foreground_fullscreen_monitor() if self.ctrl.store['hide_fullscreen'] else None
            screen=QApplication.screenAt(QPoint(round(self.ctrl.physics.body.x),round(self.ctrl.physics.body.y-1)))
            suppressed=bool(monitor and screen and monitor==native.monitor_device_for_screen(screen))
            was_suppressed=self.ctrl.presentation_suppressed
            self.ctrl.presentation_suppressed=suppressed
            if suppressed:
                self._cancel_drag()
                self.hide();self.bubble.hide()
            elif was_suppressed and not self.ctrl.hidden:
                self.show()
        self.ctrl.update(dt)
        if self.ctrl.hidden or self.ctrl.presentation_suppressed:return
        b=self.ctrl.physics.body;s=self.ctrl.store['scale']
        target_pos=QPoint(round(b.x-96*s),round(b.y-202*s))
        if self.pos()!=target_pos:self.move(target_pos)
        if self.bubble.isVisible():self.bubble.follow(self)
        state,index=self.ctrl.animation()
        cur=(state,index)
        if self._cur_anim is not None and cur!=self._cur_anim:
            prev_st,prev_idx=self._cur_anim
            # Cross-fade smoothly across state changes or wider gaze jumps (never blur brisk walk/blink steps)
            if prev_st!=state or (state=='look' and min((index-prev_idx)%16,(prev_idx-index)%16)>1):
                self._prev_anim=self._cur_anim;self._blend_until=now+0.09
        self._cur_anim=cur
        blending=self._prev_anim is not None and now<self._blend_until
        if not blending:self._prev_anim=None
        outline=self.ctrl.store['outline'] or self.underMouse() and not self.ctrl.store['clickthrough']
        shadow=self.ctrl.store['shadow'] and bool(b.support)
        key=(state,index,self._prev_anim if blending else None,s,outline,shadow)
        if key!=self._frame_key:
            self._frame_key=key
            self._apply_region_mask(state,index,s,blending,outline,shadow)
        fx_q=getattr(self.ctrl,'fx_events',None)
        if fx_q:
            while fx_q:
                ev=fx_q.popleft()
                if ev[0]=='petals':self.fx.emit_petals(ev[1])
                elif ev[0]=='milestone':self.fx.emit_petals(10)
                elif ev[0]=='alert':self.fx.emit_alert(ev[1])
        self.fx.step(
            dt,
            sleeping=(state=='sleeping'),
            thinking=bool(getattr(self.ctrl,'is_thinking',False)),
            mood=float(self.ctrl.store.get('mood',85.0) or 85.0),
        )
        self.update()

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(),Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        s=self.ctrl.store['scale'];state,index=self.ctrl.animation();dpr=self.devicePixelRatioF()
        pix=self.ctrl.sprites.pixmap(state,index,s,dpr)
        if self.ctrl.store['shadow']:
            b=self.ctrl.physics.body
            if b.support:
                shadow_scale,shadow_alpha=1.0,42
            else:
                floors=[p.top-b.y for p in self.ctrl.physics.platforms if p.left<=b.x<=p.right and p.top>=b.y]
                dist=min(floors) if floors else 999.0
                shadow_scale=max(0.0,1.0-dist/(210.0*s))
                shadow_alpha=round(38*shadow_scale*shadow_scale)
            if shadow_alpha>2:
                sw=68*s*max(0.45,shadow_scale);sh=7*s*max(0.55,shadow_scale)
                sx=96*s-sw/2;sy=197*s
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(12,24,20,round(shadow_alpha*0.55)))
                painter.drawEllipse(QRectF(sx-4*s,sy-1*s,sw+8*s,sh+2*s))
                painter.setBrush(QColor(12,24,20,shadow_alpha))
                painter.drawEllipse(QRectF(sx,sy,sw,sh))
        now=time.monotonic()
        # Subtle organic breathing, grounded footstep bounce/lean, and jump squash-stretch
        breathe_sy=1.0;bob_y=0.0;lean_deg=0.0
        last_idx=max(0,len(self.ctrl.sprites.frames[state])-1)
        if (state in ('sitting','sleeping') and index==last_idx) or (state=='look' and index==0) or (state=='idle' and index==0 and len(self.ctrl.sprites.frames['idle'])<10):
            freq=1.35 if state=='sleeping' else 2.05
            amp=0.0065 if state=='sleeping' else 0.0045
            breathe_sy=1.0+amp*(0.5+0.5*math.sin(now*freq))
        speaking_lvl=float(getattr(self.ctrl,'speaking_level',0.0) or 0.0)
        if speaking_lvl>0.04 and state not in ('walk-right','walk-left','running-right','running-left','jumping'):
            breathe_sy*=1.0+0.008*speaking_lvl
            bob_y-=1.2*speaking_lvl*s
        elif state in ('walk-right','walk-left','running-right','running-left'):
            is_run=state.startswith('running-')
            stride=self.ctrl.walk_stride(is_run)
            phase=(self.ctrl.walk_distance/stride)%1.0
            bob_y=-abs(math.sin(phase*math.pi*2.0))*(1.6 if is_run else 0.7)*s
            sign=1.0 if state.endswith('-right') else -1.0
            lean_deg=sign*((1.2 if is_run else 0.35)+0.1*math.sin(phase*math.pi*2.0))
        elif state=='jumping':
            b=self.ctrl.physics.body
            if not b.support and b.vy<-170:breathe_sy=1.028
            elif b.support and now<getattr(self.ctrl,'_land_until',0.0):breathe_sy=0.965
        painter.save()
        if abs(breathe_sy-1.0)>1e-4 or abs(bob_y)>1e-3 or abs(lean_deg)>1e-3:
            anchor_x=96.0*s;anchor_y=202.0*s
            painter.translate(anchor_x,anchor_y+bob_y)
            if abs(lean_deg)>1e-3:painter.rotate(lean_deg)
            if abs(breathe_sy-1.0)>1e-4:painter.scale(1.0,breathe_sy)
            painter.translate(-anchor_x,-anchor_y)
        target_rect=QRectF(0.0,0.0,float(self.width()),float(self.height()))
        if self.ctrl.store['outline'] or self.underMouse() and not self.ctrl.store['clickthrough']:
            tinted=self.ctrl.sprites.outline(state,index,s,dpr);painter.setOpacity(.65)
            tinted_src=QRectF(0.0,0.0,float(tinted.width()),float(tinted.height()))
            for dx,dy in [(-2,0),(2,0),(0,-2),(0,2)]:painter.drawPixmap(target_rect.translated(dx,dy),tinted,tinted_src)
            painter.setOpacity(1)
        pix_src=QRectF(0.0,0.0,float(pix.width()),float(pix.height()))
        if self._prev_anim is not None and now<self._blend_until:
            alpha=max(0.0,min(1.0,1.0-(self._blend_until-now)/0.09))
            prev_pix=self.ctrl.sprites.pixmap(self._prev_anim[0],self._prev_anim[1],s,dpr)
            prev_src=QRectF(0.0,0.0,float(prev_pix.width()),float(prev_pix.height()))
            painter.setOpacity(1.0-alpha);painter.drawPixmap(target_rect,prev_pix,prev_src)
            painter.setOpacity(alpha);painter.drawPixmap(target_rect,pix,pix_src)
            painter.setOpacity(1.0)
        else:
            painter.drawPixmap(target_rect,pix,pix_src)
        painter.restore()
        if self.ctrl.store.get('pet_fx_enabled',True):
            self.fx.paint(painter,self.width(),self.height(),s)

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.MiddleButton:
            self.toggle_quick_ask()
            event.accept()
            return
        if event.button()==Qt.MouseButton.LeftButton:
            self._press=event.globalPosition().toPoint();self._drag=False
            self._offset=event.globalPosition().toPoint()-self.pos();self._samples.clear()
            self._samples.append((time.monotonic(),self.ctrl.physics.body.x,self.ctrl.physics.body.y))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._press is not None and event.buttons()&Qt.MouseButton.LeftButton:
            point=event.globalPosition().toPoint()
            if not self._drag and (point-self._press).manhattanLength()>QApplication.startDragDistance():
                self._drag=True;self.ctrl.physics.body.dragging=True;self.ctrl.physics.body.support=None
                self.bubble.hide()
            if self._drag:
                s=self.ctrl.store['scale'];p=point-self._offset;b=self.ctrl.physics.body
                b.x=p.x()+96*s;b.y=p.y()+202*s
                self._samples.append((time.monotonic(),b.x,b.y));self.move(p)
                tracker=getattr(self.ctrl,'interactions',None)
                if tracker is not None:
                    react=tracker.update_drag(b.x)
                    if react is not None:
                        if react.pose=='failed':self.fx.emit_alert('!')
                        self.bubble.speak(react.line,self,mood_override=react.mood,hold_ms=4200)
        elif not self._drag and not self.ctrl.store['clickthrough']:
            tracker=getattr(self.ctrl,'interactions',None)
            if tracker is not None and hasattr(tracker,'update_hover_stroke'):
                s=self.ctrl.store['scale']
                st,idx=self.ctrl.animation()
                mrect=self.ctrl.sprites.mask(st,idx,s).boundingRect()
                pos=event.position()
                react=tracker.update_hover_stroke(pos.x(),pos.y(),s,mrect)
                if react is not None and hasattr(self.ctrl,'apply_stroke_reaction'):
                    line=self.ctrl.apply_stroke_reaction(react)
                    self.fx.emit_petals(6)
                    if line:
                        self.bubble.speak(line,self,mood_override=react.mood,hold_ms=4600)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and self._press is not None:
            if self._drag:
                now=time.monotonic();samples=[r for r in self._samples if now-r[0]<.14]
                vx=vy=0
                if len(samples)>1:
                    a,z=samples[0],samples[-1];dt=max(.02,z[0]-a[0]);vx=(z[1]-a[1])/dt;vy=(z[2]-a[2])/dt
                self.ctrl.clamp_recovery();self.ctrl.physics.release(vx,vy)
                self.ctrl.override_until=now+1;self.ctrl.action='idle';self.ctrl.docked=False;self.ctrl.quiet_dock=False
                tracker=getattr(self.ctrl,'interactions',None)
                if tracker is not None:tracker.reset_drag()
            else:
                if hasattr(self.ctrl,'touch_zone'):
                    from .interactions import classify_touch_zone
                    s=self.ctrl.store['scale']
                    st,idx=self.ctrl.animation()
                    mrect=self.ctrl.sprites.mask(st,idx,s).boundingRect()
                    pos=event.position()
                    zone=classify_touch_zone(pos.x(),pos.y(),s,mrect)
                    react=self.ctrl.touch_zone(zone)
                    if react is not None and self.bubble.isVisible():
                        self.bubble.speak(react.line,self,mood_override=react.mood)
                else:
                    self.ctrl.pat()
            self._press=None;self._drag=False;self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:self.ctrl.perform('jump')

    def contextMenuEvent(self,event):self.menu().exec(event.globalPos())

    def toggle_quick_ask(self):
        if self.quick_ask_bar is None:
            from .quick_ask import QuickAskBar
            data_dir=self.ctrl.store.path.parent if hasattr(self.ctrl,'store') and hasattr(self.ctrl.store,'path') else None
            if data_dir is None:
                from .storage import data_root
                data_dir=data_root()
            self.quick_ask_bar=QuickAskBar(self,self.ctrl,data_dir,open_full_chat=self.open_full_chat_fn,voice=self.voice_engine)
        self.quick_ask_bar.toggle()

    def menu(self):
        menu=QMenu();menu.setStyleSheet(menu_stylesheet())
        menu.addAction('祀 · 陪伴面板',self.open_panel)
        menu.addAction('和祀快聊一句 (Alt+S)',self.toggle_quick_ask);menu.addSeparator()
        menu.addAction('摸摸头',self.ctrl.pat)
        snacks_menu=menu.addMenu('投喂点心')
        for snack in SNACKS:
            snacks_menu.addAction(snack['name'],lambda checked=False,sid=snack['id']:self.ctrl.feed(sid))
        contact=menu.addMenu('和祀说一句')
        for title,topic in CONTACT_OPTIONS:
            contact.addAction(title,lambda checked=False,t=topic:self.ctrl.contact(t))
        poses=menu.addMenu('日常姿态')
        for text,action in [('散步','walk'),('坐下','sit'),('打个盹','sleep'),('跳一下','jump'),('招招手','wave'),('灵光一闪','special'),('认真端详','review')]:
            poses.addAction(text,lambda checked=False,a=action:self.ctrl.perform(a))
        focus_action=menu.addAction('结束专注' if self.ctrl.focus_end else '陪我专注',lambda:self.ctrl.focus())
        menu.addAction('靠边坐好',self.ctrl.dock)
        menu.addSeparator()
        modes=menu.addMenu('显示与模式设置')
        freq_menu=modes.addMenu('移动频率（防遮挡）')
        freq_group=QActionGroup(freq_menu);freq_group.setExclusive(True)
        freq_actions=[]
        cur_freq=self.ctrl.effective_move_frequency() if hasattr(self.ctrl,'effective_move_frequency') else ('off' if not self.ctrl.store.get('wander',True) else self.ctrl.store.get('move_frequency','normal'))
        for fkey,flabel in MOVE_FREQUENCY_OPTIONS:
            faction=freq_menu.addAction(flabel);faction.setCheckable(True);faction.setChecked(cur_freq==fkey)
            faction.setData(fkey);freq_group.addAction(faction)
            faction.triggered.connect(lambda checked=False,f=fkey:self.option('move_frequency',f))
            freq_actions.append(faction)
        modes.addSeparator()
        for text,key in [('自动散步','wander'),('安静陪伴','quiet_mode'),('站在窗口边缘','window_edges'),('手动模式（方向键）','manual'),('鼠标穿透（托盘恢复）','clickthrough')]:
            action=modes.addAction(text);action.setCheckable(True);action.setChecked(self.ctrl.store[key])
            action.setData(key)
            action.toggled.connect(lambda checked,k=key:self.option(k,checked))
        menu.addAction('找回祀 / 恢复鼠标交互',self.recover)
        menu.addAction('暂时隐藏',self.hide_pet);menu.addSeparator()
        menu.addAction('退出桌宠',request_exit)
        def sync_checks():
            focus_action.setText('结束专注' if self.ctrl.focus_end else '陪我专注')
            active_freq=self.ctrl.effective_move_frequency() if hasattr(self.ctrl,'effective_move_frequency') else ('off' if not self.ctrl.store.get('wander',True) else self.ctrl.store.get('move_frequency','normal'))
            for faction in freq_actions:
                faction.blockSignals(True);faction.setChecked(faction.data()==active_freq);faction.blockSignals(False)
            for action in modes.actions():
                if action.data() in {'wander','quiet_mode','window_edges','manual','clickthrough'}:
                    action.blockSignals(True);action.setChecked(self.ctrl.store[action.data()]);action.blockSignals(False)
        menu.aboutToShow.connect(sync_checks)
        return menu

    def option(self,key,value):
        if key=='quiet_mode':self.ctrl.set_quiet_mode(value);return
        if key=='move_frequency':self.ctrl.set_move_frequency(value);return
        if key=='wander':self.ctrl.set_wander(value);return
        self.ctrl.store[key]=value
        if key=='window_edges':self.ctrl.refresh_platforms()
        self.ctrl.store.save();self.ctrl.changed.emit()
        if key=='manual' and value:self.activateWindow();self.setFocus()

    def recover(self):self.ctrl.recover();self.sync();self.show();self.raise_()
    def _cancel_drag(self):
        """A hidden window may never receive the original mouse release."""
        if self.ctrl.physics.body.dragging:
            self.ctrl.physics.release(0,0)
        self._press=None;self._drag=False;self._samples.clear()
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def hide_pet(self):
        self._cancel_drag();self.ctrl.hidden=True;self.hide();self.bubble.hide()
        if self.quick_ask_bar is not None:self.quick_ask_bar.hide()

    def keyPressEvent(self,event):
        if self.ctrl.store['manual']:
            key=event.key()
            if key==Qt.Key.Key_Left:self.ctrl.keys.add('left')
            elif key==Qt.Key.Key_Right:self.ctrl.keys.add('right')
            elif key==Qt.Key.Key_Space:self.ctrl.perform('jump')
            elif key in (Qt.Key.Key_Up,Qt.Key.Key_Down):
                actions=['idle','sit','sleep','special','wave','review','think']
                index=actions.index(self.ctrl.action) if self.ctrl.action in actions else 0
                self.ctrl.perform(actions[(index+(1 if key==Qt.Key.Key_Up else -1))%len(actions)])
            elif key==Qt.Key.Key_Escape:self.option('manual',False)
    def keyReleaseEvent(self,event):
        if event.key()==Qt.Key.Key_Left:self.ctrl.keys.discard('left')
        if event.key()==Qt.Key.Key_Right:self.ctrl.keys.discard('right')
    def focusOutEvent(self,event):self.ctrl.keys.clear();super().focusOutEvent(event)
