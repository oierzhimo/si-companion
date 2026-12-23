from collections import deque
import datetime
import math
import random
import threading
import time
from PySide6.QtCore import QObject, Signal, QPoint, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from .physics import Physics, Platform
from .bond import (
    SNACKS,
    bond_progress,
    bond_stage_for,
    current_inner_activity as bond_inner_activity,
    milestone_line,
    pick_snack_reaction,
    tick_vitality,
    update_daily_presence,
)
from .companion import Companion, CONTACT_OPTIONS, format_nickname
from .context_sense import ContextCompanion
from .interactions import TouchInteractionTracker
from .storage import MOVE_FREQUENCIES
from . import native

MOVE_FREQUENCY_OPTIONS = (
    ('off', '静止（不主动移动）'),
    ('low', '低频（少移动 · 防遮挡）'),
    ('normal', '中频（默认）'),
    ('high', '高频（更活跃）'),
)

MOVE_FREQUENCY_PROFILES = {
    'off':    {'walk_weight': (0, 0),   'idle_interval': (20.0, 40.0), 'walk_duration': (0.0, 0.0)},
    'low':    {'walk_weight': (7, 4),   'idle_interval': (35.0, 75.0), 'walk_duration': (4.0, 8.0)},
    'normal': {'walk_weight': (19, 11), 'idle_interval': (12.0, 30.0), 'walk_duration': (8.0, 16.0)},
    'high':   {'walk_weight': (36, 20), 'idle_interval': (6.0, 15.0),  'walk_duration': (10.0, 20.0)},
}

class Controller(QObject):
    changed=Signal()
    speech=Signal(str)
    voice_speech=Signal(str)
    contact_reply=Signal(str)
    focus_done=Signal()
    proactive_ready=Signal(str,str)

    def __init__(self,store,sprites):
        super().__init__()
        self.store=store;self.sprites=sprites;self.physics=Physics(gravity=store['gravity'])
        self.companion=Companion()
        self.context_companion=ContextCompanion()
        self.interactions=TouchInteractionTracker()
        self.state='idle';self.state_started=time.monotonic();self.override_until=0
        self.decision_at=time.monotonic()+3;self.direction=1;self.action='idle'
        self.sleeping=False;self.focus_end=None;self.focus_duration=None;self.last_feed=0;self.last_pat=0
        self.docked=False;self.quiet_dock=False
        self.last_speech=0;self.speech_enabled=True;self.hidden=False
        self.presentation_suppressed=False
        self._paused_for_visibility=False
        self.next_check_in=time.monotonic()+random.uniform(1200,2400)
        self.walk_distance=0;self.idle_next=time.monotonic()+random.uniform(3.2,6.5)
        self.idle_clip=None;self.idle_until=0;self.idle_last=None
        self._gaze_idx=None;self._gaze_angle=None
        self._stuck_walk_time=0.0
        self.speaking_level=0.0
        self.last_interaction_at=time.monotonic()
        self.last_proactive_utterance=''
        self.last_proactive_at=0.0
        self.recent_desktop_event=''
        self.is_thinking=False
        self.fx_events=deque(maxlen=16)
        self._last_vitality_tick=time.monotonic()
        self._startup_absence_hours=0.0
        self._startup_first_meet=False
        self._last_chat_reward_at=0.0
        self._idle_check_at=0.0
        self._was_afk=False
        self._afk_greet_cooldown_until=0.0
        self._flow_deferrals=0
        self._proactive_ai_inflight=False
        self.proactive_ready.connect(self._apply_proactive_result,Qt.ConnectionType.QueuedConnection)
        self.record_session_presence()
        self.keys=set();self.last_save=time.monotonic();self.started=time.monotonic()
        self.scenes=list(QGuiApplication.screens())
        self.refresh_platforms()
        screen=QGuiApplication.primaryScreen().availableGeometry()
        b=self.physics.body
        try:
            b.x=float(store['last_x']);b.y=float(store['last_y'])
            if not any(s.geometry().adjusted(-100,-100,100,100).contains(round(b.x),round(b.y)) for s in self.scenes):raise ValueError()
        except (TypeError,ValueError):b.x=screen.right()-240;b.y=screen.bottom()-120
        self.clamp_recovery()

    def effective_nickname(self):
        return str(self.store.get('user_nickname','') or '').strip() or '管理员'

    def bond_level(self):
        return bond_stage_for(self.store.get('affinity',0)).level

    def current_inner_activity(self,now_dt=None):
        return bond_inner_activity(
            dt=now_dt,
            energy=float(self.store.get('energy',88.0) or 88.0),
            mood=float(self.store.get('mood',85.0) or 85.0),
            state=self.state,
        )

    def record_session_presence(self,now_dt=None):
        absence_hours,is_first_meet=update_daily_presence(self.store,now_dt=now_dt)
        self._startup_absence_hours=absence_hours
        self._startup_first_meet=is_first_meet
        cur_lvl=self.bond_level()
        if int(self.store.get('unlocked_bond_level',1) or 1)<cur_lvl:
            self.store['unlocked_bond_level']=cur_lvl
        return absence_hours,is_first_meet

    def _check_bond_milestone(self):
        stage=bond_stage_for(self.store.get('affinity',0))
        unlocked=int(self.store.get('unlocked_bond_level',1) or 1)
        if stage.level>unlocked:
            self.store['unlocked_bond_level']=stage.level
            msg=milestone_line(stage.level,self.effective_nickname())
            self.fx_events.append(('milestone',stage.level))
            self.store.log(f'羁绊迈入 Lv.{stage.level}「{stage.name}」')
            self.recent_desktop_event=f'羁绊升级至 Lv.{stage.level}「{stage.name}」'
            self.last_proactive_utterance=msg
            self.last_proactive_at=time.monotonic()
            self.say(msg,True)
            return stage
        return None

    def set_user_nickname(self,nickname):
        clean=str(nickname or '').strip()[:20]
        if clean=='管理员':clean=''
        if self.store.get('user_nickname','')!=clean:
            self.store['user_nickname']=clean
            self.store.save()
            self.changed.emit()

    def _apply_proactive_result(self,line,pose):
        self._proactive_ai_inflight=False
        if not line or self.focus_end or self.store['quiet_mode'] or self.hidden or self.presentation_suppressed:
            return
        if pose in ('wave','sit','review','special','sleep'):
            self.perform(pose,announce=False,log_event=False)
        self.last_proactive_utterance=line
        self.last_proactive_at=time.monotonic()
        self.say(line)

    def on_chat_turn_completed(self,user_text,reply_text='',mood=None):
        now=time.monotonic()
        self.last_interaction_at=now
        self.recent_desktop_event='刚和对方聊了几句'
        try:
            from .memory import classify_user_emotion, extract_nickname_from_text
            nick=extract_nickname_from_text(user_text)
            if nick:
                self.set_user_nickname(nick)
            emo=classify_user_emotion(user_text)
        except Exception:
            emo='neutral'
        if emo=='tired_sad':
            self.recent_desktop_event='刚安抚过有些疲惫的对方'
        elif emo=='happy_proud':
            self.recent_desktop_event='刚一起分享了一件开心事'
            self.fx_events.append(('petals',6))
        if now-self._last_chat_reward_at>=45.0:
            self._last_chat_reward_at=now
            if self.store.sync_ledger is None:
                self.store['affinity']=float(self.store.get('affinity',0) or 0)+1
            mood_boost=4.0 if emo=='happy_proud' else 2.0
            self.store['mood']=min(100.0,float(self.store.get('mood',85.0) or 85.0)+mood_boost)
            self._check_bond_milestone()
            self.changed.emit()

    def apply_stroke_reaction(self,reaction):
        if reaction is None:return None
        now=time.monotonic()
        self.last_interaction_at=now
        if self.store.sync_ledger is not None:
            self.store.record_sync('pat')
        else:
            self.store['pats']+=1
            self.store['affinity']+=reaction.affinity_delta
        self.store['mood']=min(100,self.store['mood']+reaction.mood_delta)
        pose=reaction.pose if reaction.pose in ('wave','special','review','sit','idle','failed') else 'sit'
        self.perform(pose,announce=False)
        self.fx_events.append(('petals',6))
        self.recent_desktop_event='被温柔地顺毛摸头'
        line=format_nickname(reaction.line,self.effective_nickname())
        self.say(line,True)
        self._check_bond_milestone()
        self.changed.emit()
        return line

    def startup_greeting(self,now_dt=None):
        if self.store.get('quiet_mode',False) or self.hidden or self.presentation_suppressed or self.focus_end:
            return None
        dt=now_dt or datetime.datetime.now()
        if self._startup_first_meet:
            kind='first_meet'
        elif self._startup_absence_hours>=48.0:
            kind='long_absence'
        elif 0.0<self._startup_absence_hours<3.5:
            kind='short_return'
        elif dt.hour>=23 or dt.hour<5:
            kind='late_night'
        elif 5<=dt.hour<12:
            kind='morning'
        elif 12<=dt.hour<18:
            kind='afternoon'
        else:
            kind='evening'
        streak=int(self.store.get('companion_streak_days',1) or 1)
        line=self.companion.choose_greeting(
            kind,
            nickname=self.effective_nickname(),
            streak_days=streak,
            absence_hours=self._startup_absence_hours,
        )
        self.last_proactive_utterance=line
        self.last_proactive_at=time.monotonic()
        self.recent_desktop_event='刚上线互相打了招呼'
        self.fx_events.append(('petals',5))
        self.perform('wave',announce=False,log_event=False)
        self.say(line,True)
        return line

    def set_state(self,state):
        if state not in self.sprites.frames:state='idle'
        if self.state!=state:
            self.state=state;self.state_started=time.monotonic();self.changed.emit()

    def say(self,text,force=False):
        now=time.monotonic()
        if not self.hidden and not self.presentation_suppressed and (force or now-self.last_speech>4):
            self.last_speech=now
            if self.store['bubbles']:self.speech.emit(text)
            if force:self.voice_speech.emit(text)

    def refresh_platforms(self):
        self.scenes=list(QGuiApplication.screens())
        floors=[]
        for s in self.scenes:
            g=s.availableGeometry()
            floors.append(Platform('floor:'+s.name(),g.left()+16,g.right()-16,g.bottom()-self.store['bottom_offset'],True))
        windows=native.window_platforms(self.scenes,headroom=self.sprite_headroom()) if self.store['window_edges'] else []
        self.physics.set_platforms(floors+windows)

    def sprite_headroom(self):
        """Logical screen margin needed to keep the visible figure below the top edge."""
        scale=self.store['scale']
        top=self.sprites.mask('idle',0,scale).boundingRect().top()
        return max(8,202*scale-top)

    def clamp_recovery(self):
        b=self.physics.body
        if not self.scenes:return
        screen=min(self.scenes,key=lambda s:(s.availableGeometry().center().x()-b.x)**2+(s.availableGeometry().center().y()-b.y)**2)
        g=screen.availableGeometry()
        scale=self.store['scale'];half_width=96*scale
        lo_x,hi_x=g.left()+half_width+8,g.right()-half_width-8
        if lo_x>hi_x:lo_x=hi_x=(g.left()+g.right())/2
        lo_y,hi_y=g.top()+202*scale+8,g.bottom()-self.store['bottom_offset']-6*scale
        if lo_y>hi_y:lo_y=hi_y=(g.top()+g.bottom())/2
        b.x=max(lo_x,min(hi_x,b.x))
        b.y=max(lo_y,min(hi_y,b.y))

    def clamp_for_scale(self):
        b=self.physics.body
        if not self.scenes:return
        screen=min(self.scenes,key=lambda s:(s.availableGeometry().center().x()-b.x)**2+(s.availableGeometry().center().y()-b.y)**2)
        g=screen.availableGeometry()
        scale=self.store['scale'];half_width=96*scale
        lo_x,hi_x=g.left()+half_width+8,g.right()-half_width-8
        if lo_x>hi_x:lo_x=hi_x=(g.left()+g.right())/2
        b.x=max(lo_x,min(hi_x,b.x))
        lo_y=g.top()+202*scale+8;floor_y=g.bottom()-self.store['bottom_offset']
        if b.support:
            if b.y<lo_y:
                b.support=None
                b.y=(g.top()+g.bottom())/2 if lo_y>floor_y else min(lo_y,floor_y)
            elif b.y>floor_y:
                b.y=floor_y
        else:
            hi_y=floor_y-6*scale
            if lo_y>hi_y:lo_y=hi_y=(g.top()+g.bottom())/2
            b.y=max(lo_y,min(hi_y,b.y))

    def _walk_margin(self,screen):
        """Keep the whole sprite canvas inside a screen while walking."""
        g=screen.availableGeometry()
        return min(96*self.store['scale'],max(0,(g.width()-2)/2))

    def _screen_walk_bounds(self,x,y):
        """Return (safe_left, safe_right) for the contiguous screen band at height y."""
        if not self.scenes:return None
        ry=round(y)
        band_screens=[s for s in self.scenes if s.availableGeometry().top()-2<=ry<=s.availableGeometry().bottom()+2]
        if not band_screens:
            nearest=min(self.scenes,key=lambda s:(s.availableGeometry().center().x()-x)**2+(s.availableGeometry().center().y()-y)**2)
            band_screens=[nearest]
        band_screens.sort(key=lambda s:s.availableGeometry().left())
        bands=[]
        for s in band_screens:
            g=s.availableGeometry()
            if bands and g.left()<=bands[-1][1]+2:
                prev_left,prev_right,left_s,_=bands[-1]
                bands[-1]=(prev_left,max(prev_right,g.right()),left_s,s)
            else:
                bands.append((g.left(),g.right(),s,s))
        chosen=min(bands,key=lambda item:0 if item[0]<=x<=item[1] else min(abs(x-item[0]),abs(x-item[1])))
        band_left,band_right,left_s,right_s=chosen
        safe_left=band_left+self._walk_margin(left_s)
        safe_right=band_right-self._walk_margin(right_s)
        if safe_left>safe_right:
            mid=(band_left+band_right)/2.0
            return mid,mid
        return float(safe_left),float(safe_right)

    def _walk_inside(self,x,y):
        bounds=self._screen_walk_bounds(x,y)
        if bounds is None:return False
        ry=round(y)
        if not any(s.availableGeometry().top()-2<=ry<=s.availableGeometry().bottom()+2 for s in self.scenes):
            return False
        return bounds[0]<=x<=bounds[1]

    def _pick_inward_direction(self,bounds=None):
        b=self.physics.body
        if bounds is None:
            bounds=self._screen_walk_bounds(b.x,b.y-1)
        if bounds is not None:
            safe_left,safe_right=bounds
            if b.x>=safe_right-16:return -1
            if b.x<=safe_left+16:return 1
        return random.choice([-1,1])

    def effective_move_frequency(self):
        if not self.store['wander']:return 'off'
        freq=self.store.get('move_frequency','normal')
        return freq if freq in MOVE_FREQUENCIES else 'normal'

    def set_move_frequency(self,freq):
        if freq not in MOVE_FREQUENCIES:
            raise ValueError(f'Unknown move frequency: {freq}')
        now=time.monotonic()
        self.store['move_frequency']=freq
        self.store['wander']=(freq!='off')
        self.store.save()
        if freq=='off':
            if self.action=='walk' and not self.store['manual']:
                self.action='idle'
                self._stuck_walk_time=0.0
        else:
            lo,hi=MOVE_FREQUENCY_PROFILES[freq]['idle_interval']
            if self.action!='walk' and self.decision_at>now+hi:
                self.decision_at=now+random.uniform(lo,hi)
        self.changed.emit()

    def set_wander(self,enabled):
        enabled=bool(enabled)
        if not enabled:
            self.set_move_frequency('off')
            return
        freq=self.store.get('move_frequency','normal')
        if freq not in MOVE_FREQUENCIES or freq=='off':
            freq='normal'
        self.set_move_frequency(freq)

    def recover(self):
        self.store['clickthrough']=False;self.hidden=False;self.sleeping=False
        self.focus_end=None;self.docked=False;self.quiet_dock=False
        g=QGuiApplication.primaryScreen().availableGeometry();b=self.physics.body
        b.x=g.right()-250;b.y=g.top()+min(450,g.height()*.5);b.vx=b.vy=0;b.support=None;b.dragging=False
        self.action='idle';self.override_until=0;self.decision_at=time.monotonic()+4
        self.clamp_recovery()
        self.say(self.companion.choose('return'),True);self.changed.emit()

    def dock(self):
        self._dock(True)
        self.quiet_dock=False

    def set_quiet_mode(self,value):
        self.store['quiet_mode']=value;self.store.save()
        if value:
            # Quiet mode settles into the seated pose, so do not leave a stale
            # sleeping flag suppressing later idle eye tracking.
            self.sleeping=False
        if not value and self.quiet_dock:
            self.quiet_dock=False;self.docked=False;self.override_until=0
            self.action='idle';self.decision_at=time.monotonic()+4;self.sleeping=False
        self.changed.emit()

    def _dock(self,hold):
        """Put the figure at the screen edge and stop autonomous movement."""
        self.quiet_dock=False
        b=self.physics.body
        screen=QGuiApplication.screenAt(QPoint(round(b.x),round(b.y))) or QGuiApplication.primaryScreen()
        g=screen.availableGeometry();scale=self.store['scale']
        # Body coordinates mark the sprite's horizontal center. Keep its full
        # 192 px canvas inside the usable screen when docking.
        b.x=g.right()-96*scale-8;b.y=g.bottom()-self.store['bottom_offset']-6*scale
        b.vx=b.vy=0;b.support=None;self.sleeping=False
        self.action='sit';self.docked=hold
        self.override_until=float('inf') if hold else (self.focus_end or time.monotonic()+30)
        self.changed.emit()

    def perform(self,action,announce=True,log_event=True):
        now=time.monotonic();self.sleeping=False
        self.docked=False;self.quiet_dock=False
        self.action=action;self.override_until=now+{'sit':18,'sleep':999999,'wave':2.2,'think':5,'review':5,'special':4,'idle':8}.get(action,5)
        self.physics.body.vx=0
        if action=='sleep':self.sleeping=True;self.say('借你桌面一角。醒来再继续。',True) if announce else None
        elif action=='walk':
            self.override_until=0;self.decision_at=now+random.uniform(6,12);self.action='walk'
            self.direction=self._pick_inward_direction();self._stuck_walk_time=0.0
            self.say('别急，我随处看看。',True) if announce else None
        elif action=='jump':
            if self.physics.jump(520):self.override_until=now+1.2;self.say('这点高度，还难不倒我。',True) if announce else None
            else:self.override_until=0
        elif action=='sit' and announce:self.say('坐一会儿。你继续，我看着。',True)
        elif action=='wave' and announce:self.say('找我？这次又有什么新鲜事。',True)
        elif action=='special' and announce:self.say('嗯……这个念头，倒值得留住。',True)
        if log_event:
            self.store.log({'sit':'她在桌边坐下','sleep':'她安静休息','walk':'她开始散步','jump':'她轻轻一跃','wave':'她向你招手','think':'她在思考','review':'她认真端详','special':'她有了一个新主意'}.get(action,'她回到了你身边'))
        self.changed.emit()

    def pat(self):
        now=time.monotonic()
        if now-self.last_pat<1:return
        self.last_pat=now;self.last_interaction_at=now
        if self.store.sync_ledger is not None:self.store.record_sync('pat')
        else:self.store['pats']+=1;self.store['affinity']+=1
        self.store['mood']=min(100,self.store['mood']+2)
        self.fx_events.append(('petals',5))
        self.recent_desktop_event='被轻轻摸了摸头'
        self.perform('wave',announce=False)
        self.say(self.companion.choose('pat',nickname=self.effective_nickname(),bond_level=self.bond_level()),True)
        self._check_bond_milestone()

    def touch_zone(self,zone):
        """Respond playfully according to which anatomical zone of Si was clicked."""
        now=time.monotonic()
        if now-self.last_pat<0.85:return None
        self.last_pat=now;self.last_interaction_at=now
        reaction=self.interactions.react_zone(zone,now_mono=now)
        if self.store.sync_ledger is not None:
            self.store.record_sync('pat')
        else:
            self.store['pats']+=1
            self.store['affinity']+=reaction.affinity_delta
        self.store['mood']=min(100,self.store['mood']+reaction.mood_delta)
        pose=reaction.pose if reaction.pose in ('wave','special','review','sit','idle','failed') else 'wave'
        self.perform(pose,announce=False)
        self._last_touch_mood=reaction.mood
        if zone=='horns':self.fx_events.append(('alert','!'))
        else:self.fx_events.append(('petals',5))
        self.recent_desktop_event={'horns':'被碰了碰龙角','head':'被摸了摸头','face':'被戳了戳脸颊','wings_jade':'被碰了碰墨翼与青玉印','tail_hem':'被轻碰了尾巴'}.get(zone,'和对方贴近互动')
        line=format_nickname(reaction.line,self.effective_nickname())
        self.say(line,True)
        self._check_bond_milestone()
        return reaction

    def feed(self,snack_id=None):
        now=time.monotonic()
        if now-self.last_feed<20:
            self.say(format_nickname('慢一点，先让我尝完这一口。',self.effective_nickname()),True);return
        self.last_feed=now;self.last_interaction_at=now
        if snack_id is not None:
            snack,line=pick_snack_reaction(snack_id,nickname=self.effective_nickname())
            aff_delta=int(snack['affinity'])
            mood_delta=int(snack['mood'])
            energy_delta=float(snack['energy'])
            pose=snack.get('pose','special')
            log_text=f'你请她尝了{snack["name"]}'
            self.recent_desktop_event=f'刚尝了对方递来的{snack["name"]}'
        else:
            aff_delta=3;mood_delta=8;energy_delta=8.0;pose='special'
            line=self.companion.choose('feed',nickname=self.effective_nickname(),bond_level=self.bond_level())
            log_text='你送了她一份点心'
            self.recent_desktop_event='刚收下对方送的点心'
        if self.store.sync_ledger is not None:self.store.record_sync('snack')
        else:self.store['snacks']+=1;self.store['affinity']+=aff_delta
        self.store['mood']=min(100,self.store['mood']+mood_delta)
        self.store['energy']=min(100.0,float(self.store.get('energy',88.0) or 88.0)+energy_delta)
        self.fx_events.append(('petals',6))
        self.perform(pose,announce=False);self.say(line,True)
        self.store.log(log_text)
        self._check_bond_milestone()
        self.changed.emit()

    def contact(self,topic):
        """Reply only to an explicit choice; never infer the user's real activity."""
        if topic not in {key for _,key in CONTACT_OPTIONS}:raise ValueError('Unknown contact topic')
        if topic=='quiet':
            self.store['quiet_mode']=True;self.store.save();self._dock(True);self.quiet_dock=True
        elif not self.focus_end:
            pose={'create':'special','stuck':'review','tired':'sit','painting':'special'}.get(topic,'review')
            self.perform(pose,announce=False)
        reply=self.companion.choose(topic)
        self.contact_reply.emit(reply)
        self.say(reply,True)
        return reply

    def focus(self,minutes=None):
        if self.focus_end:
            self.focus_end=None;self.override_until=0;self.action='idle';self.docked=False;self.quiet_dock=False
            self.focus_duration=None
            self.sleeping=False;self.decision_at=time.monotonic()+random.uniform(3,7)
            self.say('好，歇一会儿。我们不赶。',True)
        else:
            minutes=minutes or self.store['focus_minutes'];self.focus_duration=int(minutes)
            self.focus_end=time.monotonic()+minutes*60
            self.sleeping=False;self.action='sit';self.override_until=time.monotonic()+minutes*60
            if self.store['auto_dock']:self._dock(False)
            self.say(self.companion.choose('focus_start'),True);self.store.log(f'一起开始 {int(minutes)} 分钟专注')
        self.changed.emit()

    def gaze(self):
        b=self.physics.body;cursor=QCursor.pos();scale=self.store['scale']
        dx=cursor.x()-b.x;dy=cursor.y()-(b.y-125*scale)
        if abs(dx)+abs(dy)<40 or dx*dx+dy*dy>(650*scale)**2:
            self._gaze_idx=None;self._gaze_angle=None
            return 'idle',None
        angle=(math.degrees(math.atan2(dx,-dy))+360)%360
        if self._gaze_idx is not None and self._gaze_angle is not None:
            diff=abs(((angle-self._gaze_angle+180)%360)-180)
            if diff<10.0:
                return 'look',self._gaze_idx
        idx=int((angle+11.25)//22.5)%16
        self._gaze_idx=idx;self._gaze_angle=angle
        return 'look',idx

    def _window_turn_margin(self,speed,dt,current_vx=0.0):
        """Space needed to reverse smoothly before a narrow window ledge ends.

        The controller's walk speed eases toward its target at 9/s, so a full
        reversal still carries the body roughly current/9 pixels forward.  Add
        one simulation step and a small guard band; keep it independent of the
        sprite canvas because ledges are allowed to be narrower than the art.
        """
        v=max(abs(float(speed)),abs(float(current_vx)),1.0)
        return v/9+v*max(dt,.016)+4.0

    def _guide_window_walk(self,now,dt,velocity,safe_bounds=None):
        """Turn before a window ledge or screen edge ends; wait on ledges too short to pace."""
        b=self.physics.body
        support=None
        if b.support and b.support.startswith('window:'):
            # Read the current segment every frame: a moved or occluded window
            # may have replaced the old key/bounds underneath the pet.
            support=next((p for p in self.physics.platforms if p.key==b.support),None)
        if support is None:
            return velocity
        eff_left=max(support.left,safe_bounds[0]) if safe_bounds is not None else support.left
        eff_right=min(support.right,safe_bounds[1]) if safe_bounds is not None else support.right
        if eff_left>eff_right:
            self.action='idle'
            self.decision_at=now+random.uniform(5,12)
            return 0.0
        speed=float(self.store['speed'])
        margin=self._window_turn_margin(speed,dt,b.vx)
        left=eff_left+margin;right=eff_right-margin
        # Require about half a second of clear travel between the two turn
        # points.  Otherwise the pet would flip direction every few frames or
        # step off while braking, so let the walk settle back into idle.
        if right-left<max(24.0,speed*.5):
            center=(eff_left+eff_right)/2
            outside=b.x<left or b.x>right
            if outside:
                self.direction=1 if b.x<center else -1
                if safe_bounds is not None:
                    if (self.direction>0 and b.x>=safe_bounds[1]-0.5) or (self.direction<0 and b.x<=safe_bounds[0]+0.5):
                        self.action='idle'
                        self.decision_at=now+random.uniform(5,12)
                        return 0.0
                if right>=left:
                    # Keep steering back into the safe corridor; settle only
                    # after there is enough room to brake inside it.
                    return self.direction*speed
            self.action='idle'
            self.decision_at=now+random.uniform(5,12)
            if outside:
                # No safe corridor at all: one inward nudge, then let the
                # normal smoother brake instead of pacing.
                return self.direction*speed
            return 0.0
        # Once a direction is flipped it points away from this edge, so the
        # same test cannot fire again on the next frame.
        if self.direction>0 and b.x>=right:
            self.direction=-1
            return -speed
        if self.direction<0 and b.x<=left:
            self.direction=1
            return speed
        return velocity

    def update(self,dt):
        now=time.monotonic();b=self.physics.body
        self.physics.gravity=self.store['gravity']
        if now-self._last_vitality_tick>=10.0:
            v_dt=now-self._last_vitality_tick
            self._last_vitality_tick=now
            tick_vitality(
                self.store,
                v_dt,
                last_interaction_sec=max(0.0,now-self.last_interaction_at),
                state=self.state,
            )
        if self.focus_end and now>=self.focus_end:
            self.focus_end=None
            if self.store.sync_ledger is not None:
                self.store.record_sync('focus_completed',{'minutes':self.focus_duration or int(self.store['focus_minutes'])})
            else:self.store['focus_sessions']+=1;self.store['affinity']+=5
            self.focus_duration=None
            self.override_until=0;self.docked=False;self.quiet_dock=False
            self.recent_desktop_event='刚一起完成了一段专注'
            self.fx_events.append(('petals',7))
            self.perform('wave',announce=False)
            self.say(self.companion.choose('focus_done',nickname=self.effective_nickname(),bond_level=self.bond_level()),True)
            self._check_bond_milestone()
            self.focus_done.emit()
        if now>=self._idle_check_at:
            self._idle_check_at=now+2.0
            idle_sec=native.user_idle_seconds()
            if idle_sec>=900.0:
                self._was_afk=True
            elif self._was_afk and idle_sec<5.0:
                self._was_afk=False
                if (now>=self._afk_greet_cooldown_until
                        and not (self.focus_end or self.store['quiet_mode'] or self.hidden or self.presentation_suppressed)):
                    self._afk_greet_cooldown_until=now+1800.0
                    line=self.companion.choose_greeting('afk_return',nickname=self.effective_nickname())
                    self.last_proactive_utterance=line
                    self.last_proactive_at=now
                    self.recent_desktop_event='欢迎对方暂离回到电脑前'
                    self.fx_events.append(('petals',5))
                    self.perform('wave',announce=False,log_event=False)
                    self.say(line)
        if now>=self.next_check_in:
            if (not (self.focus_end or self.store['quiet_mode'] or self.hidden)
                    and native.user_idle_seconds()<5.0 and self._flow_deferrals<3):
                self._flow_deferrals+=1
                self.next_check_in=now+90.0
            else:
                self._flow_deferrals=0
                self.next_check_in=now+random.uniform(900,1800)
                if not (self.focus_end or self.store['quiet_mode'] or self.hidden):
                    contextual=None
                    mem_fact=''
                    if self.store.get('context_awareness',True):
                        mem_store=None
                        try:
                            mem_db=self.store.path.parent/'memory.db'
                            if mem_db.is_file():
                                from .memory import MemoryStore
                                mem_store=MemoryStore(mem_db)
                        except Exception:
                            mem_store=None
                        contextual=self.context_companion.pick_proactive_line(
                            self.store,
                            memory_store=mem_store,
                            nickname=self.effective_nickname(),
                            bond_level=self.bond_level(),
                        )
                        if contextual is None and mem_store is not None:
                            try:
                                cand=mem_store.pick_recall_candidate(mark_recalled=False)
                                if cand:mem_fact=str(cand.get('fact','') or '')
                            except Exception:
                                pass
                    if contextual is not None:
                        line,pose=contextual
                        line=format_nickname(line,self.effective_nickname())
                        if pose in ('wave','sit','review','special','sleep'):
                            self.perform(pose,announce=False,log_event=False)
                        self.last_proactive_utterance=line
                        self.last_proactive_at=now
                        self.say(line)
                    else:
                        fallback_line=self.companion.choose('check_in',nickname=self.effective_nickname(),bond_level=self.bond_level())
                        mm_file=self.store.path.parent/'multimodal_conversation.json'
                        if self.store.get('proactive_ai_chat',True) and mm_file.is_file() and not self._proactive_ai_inflight:
                            self._proactive_ai_inflight=True
                            fg_cat=getattr(self.context_companion,'_last_category','general')
                            def _bg_proactive():
                                from .context_sense import try_generate_ai_check_in
                                res=try_generate_ai_check_in(
                                    self.store.path.parent,
                                    self.store,
                                    self,
                                    memory_fact=mem_fact,
                                    fg_category=fg_cat,
                                )
                                if res is not None:
                                    self.proactive_ready.emit(res[0],res[1])
                                else:
                                    self.proactive_ready.emit(fallback_line,'')
                            threading.Thread(target=_bg_proactive,daemon=True,name='si-proactive-ai').start()
                        else:
                            self.last_proactive_utterance=fallback_line
                            self.last_proactive_at=now
                            self.say(fallback_line)
        # Keep focus/journal clocks alive while the pet is not visible, but
        # do not let it wander or accumulate a throw behind a fullscreen app.
        if self.hidden or self.presentation_suppressed:
            if not self._paused_for_visibility:
                b.vx=b.vy=0
            self._paused_for_visibility=True
            self._save_progress(now)
            return
        if self._paused_for_visibility:
            self._paused_for_visibility=False
            if not self.store['manual']:
                if self.action=='walk':self.action='idle'
                self.decision_at=max(self.decision_at,now+3)
        velocity=None
        if b.dragging:
            self.set_state('jumping');return
        bounds=self._screen_walk_bounds(b.x,b.y-1)
        if self.store['manual']:
            velocity=(int('right' in self.keys)-int('left' in self.keys))*self.store['speed']
        elif now<self.override_until:
            velocity=0
        elif self.focus_end or self.store['quiet_mode']:
            self.action='sit';self.sleeping=False;velocity=0
        elif now>=self.decision_at:
            hour=datetime.datetime.now().hour
            mood=float(self.store['mood'])
            affinity=float(self.store['affinity'])
            late_night=(hour>=22 or hour<5)
            cheerful=(mood>=75 or affinity>=15)
            freq=self.effective_move_frequency()
            profile=MOVE_FREQUENCY_PROFILES[freq]
            walk_w=profile['walk_weight'][1 if late_night else 0]
            if walk_w>0:
                actions=['idle','walk','sit','sleep','special','wave']
                weights=[
                    54 if not late_night else 46,
                    walk_w,
                    15,
                    10 if late_night else (5 if mood<40 else 3),
                    4 if cheerful else 2,
                    3 if cheerful else 1,
                ]
            else:
                actions=['idle','sit','special','sleep']
                weights=[70,22,4 if cheerful else 2,6 if late_night else 2]
            self.action=random.choices(actions,weights)[0]
            self.direction=self._pick_inward_direction(bounds)
            interval=profile['walk_duration'] if self.action=='walk' else profile['idle_interval']
            self.decision_at=now+random.uniform(*interval)
        if not self.store['manual'] and self.action=='walk' and now>=self.override_until and not (self.focus_end or self.store['quiet_mode']):
            velocity=self.direction*self.store['speed']
        # Guard against walking outward past screen boundaries or corner ledges.
        if velocity and b.support and bounds is not None:
            safe_left,safe_right=bounds
            step_dt=max(dt,0.016)
            if self.store['manual']:
                if velocity>0 and (b.x>=safe_right-0.5 or b.x+velocity*step_dt>safe_right):
                    if b.x>=safe_right-0.5:
                        velocity=0.0;b.vx=min(0.0,b.vx)
                    else:
                        velocity=max(0.0,(safe_right-b.x)/step_dt)
                elif velocity<0 and (b.x<=safe_left+0.5 or b.x+velocity*step_dt<safe_left):
                    if b.x<=safe_left+0.5:
                        velocity=0.0;b.vx=max(0.0,b.vx)
                    else:
                        velocity=min(0.0,(safe_left-b.x)/step_dt)
            elif self.action=='walk':
                if b.support.startswith('window:'):
                    # Window ledges are narrower than the screen: intersect with
                    # screen bounds so corner ledges never trap the pet.
                    velocity=self._guide_window_walk(now,dt,velocity,safe_bounds=bounds)
                else:
                    speed=float(self.store['speed'])
                    brake=max(abs(b.vx),abs(velocity))/9.0+abs(velocity)*step_dt+1.0
                    if safe_right-safe_left<24.0:
                        self.action='idle';self.decision_at=now+random.uniform(6,12);velocity=0.0
                    elif self.direction>0 and (b.x>=safe_right-0.5 or b.x+brake>=safe_right):
                        self.direction=-1;velocity=-speed
                        if b.x>=safe_right-0.5 and b.vx>0:b.vx=0.0
                    elif self.direction<0 and (b.x<=safe_left+0.5 or b.x-brake<=safe_left):
                        self.direction=1;velocity=speed
                        if b.x<=safe_left+0.5 and b.vx<0:b.vx=0.0
        if b.support:
            target_velocity=velocity or 0
            blend=1-math.exp(-min(dt,.2)*9)
            velocity=b.vx+(target_velocity-b.vx)*blend
            if abs(velocity)<.5:velocity=0
            if bounds is not None:
                safe_left,safe_right=bounds
                if b.x>=safe_right-0.5 and velocity>0:velocity=0.0
                elif b.x<=safe_left+0.5 and velocity<0:velocity=0.0
        old_x=b.x;was_grounded=bool(b.support)
        impact=self.physics.step(dt,velocity,restitution=0.12)
        post_bounds=self._screen_walk_bounds(b.x,b.y-1)
        if post_bounds is not None:
            safe_left,safe_right=post_bounds
            if was_grounded and b.support:
                if b.x>safe_right:
                    if old_x<=safe_right+0.5:b.x=safe_right
                    elif b.x>old_x:b.x=old_x
                    if b.vx>0:b.vx=0.0
                elif b.x<safe_left:
                    if old_x>=safe_left-0.5:b.x=safe_left
                    elif b.x<old_x:b.x=old_x
                    if b.vx<0:b.vx=0.0
            elif not b.support:
                if b.x>safe_right and b.vx>0:b.x=safe_right;b.vx=0.0
                elif b.x<safe_left and b.vx<0:b.x=safe_left;b.vx=0.0
                nearest_screen=min(self.scenes,key=lambda s:(s.availableGeometry().center().x()-b.x)**2+(s.availableGeometry().center().y()-b.y)**2)
                top_limit=nearest_screen.availableGeometry().top()+8
                if b.y<top_limit and b.vy<0:b.y=top_limit;b.vy=0.0
        moved_x=abs(b.x-old_x)
        if not was_grounded and b.support:
            self._land_until=now+0.18
        if was_grounded and b.support:self.walk_distance+=moved_x
        if not self.store['manual'] and self.action=='walk' and b.support and dt>0:
            if moved_x<0.05*max(dt*60.0,1.0):
                self._stuck_walk_time+=dt
                if self._stuck_walk_time>=0.25:
                    self.action='idle';self.decision_at=now+random.uniform(6,12);b.vx=0.0;self._stuck_walk_time=0.0
            else:
                self._stuck_walk_time=0.0
        else:
            self._stuck_walk_time=0.0
        if not b.support:
            self.set_state('jumping')
        elif abs(b.vx)>12 and (dt<=0 or moved_x>1e-4):
            sprint_threshold=max(175.0,float(self.store['speed'])*1.48)
            if abs(b.vx)>=sprint_threshold:
                self.set_state('running-right' if b.vx>0 else 'running-left')
            else:
                self.set_state('walk-right' if b.vx>0 else 'walk-left')
        else:
            action=self.action
            if now>=self.override_until and action not in {'idle','walk','sit','sleep','special'}:action='idle'
            if action=='walk':action='idle'
            state={'sit':'sitting','sleep':'sleeping','wave':'waving','think':'running','special':'running','review':'review','failed':'failed','jump':'idle'}.get(action,'idle')
            self.set_state(state)
        if impact>900:self.say('落地。下次先打个招呼？')
        # Recover after display removal or an externally moved window leaving virtual desktop.
        if not any(s.geometry().adjusted(-220,-800,220,400).contains(round(b.x),round(b.y)) for s in self.scenes):self.clamp_recovery()
        self._save_progress(now)

    def _save_progress(self,now):
        b=self.physics.body
        if now-self.last_save>15:
            self.store['total_seconds']+=now-self.last_save
            self.store['last_x']=b.x;self.store['last_y']=b.y
            self.store.save();self.last_save=now;self.changed.emit()

    def walk_stride(self,running=False):
        return max(28.0,(148.0 if running else 112.0)*float(self.store['scale']))

    def animation(self):
        now=time.monotonic();elapsed=(now-self.state_started)*1000
        if self.state.startswith('walk-') or self.state in ('running-right','running-left'):
            count=len(self.sprites.frames[self.state])
            stride=self.walk_stride(self.state.startswith('running-'))
            return self.state,int(self.walk_distance/stride*count)%count
        if self.state=='jumping':
            b=self.physics.body
            count=len(self.sprites.frames['jumping'])
            if count>=5:
                if not b.support:
                    if b.vy<-170:return 'jumping',1
                    if b.vy<=170:return 'jumping',2
                    return 'jumping',3
                return 'jumping',4 if now<getattr(self,'_land_until',0.0) else 0
        if self.state=='waving':
            count=len(self.sprites.frames['waving'])
            if count>=10:
                total=sum(self.sprites.durations['waving'])
                if elapsed>=total:return 'waving',count-1
                return 'waving',self.sprites.index('waving',elapsed)
            if count>=4:
                peak=count-1
                sway_lo=max(1,count//2)
                seq=list(range(0,count))+list(range(peak-1,sway_lo-1,-1))+list(range(sway_lo+1,count))+list(range(peak-1,-1,-1))+[0]
                step_ms=75 if count>=6 else 125
                return 'waving',seq[int(elapsed//step_ms)%len(seq)]
        if self.state=='idle':
            fluid=len(self.sprites.frames['idle'])>=10
            if now>=self.idle_next:
                choices=['waiting','review'] if fluid else ['blink','breathe','waiting','review']
                choices=[c for c in choices if c!=self.idle_last]
                weight_map={'blink':7,'breathe':5,'waiting':1,'review':1}
                self.idle_clip=random.choices(choices,[weight_map[c] for c in choices])[0]
                self.idle_last=self.idle_clip;self.idle_started=now
                if self.idle_clip=='blink':duration=.32
                elif self.idle_clip=='breathe':duration=1.30
                else:duration=sum(self.sprites.durations[self.idle_clip])/1000
                self.idle_until=now+duration;self.idle_next=self.idle_until+(random.uniform(9.0,16.0) if fluid else random.uniform(3.8,7.8))
            if now<self.idle_until:
                if self.idle_clip=='blink':return 'idle',min(3,1+int((now-self.idle_started)/.11))
                if self.idle_clip=='breathe':
                    seq=(0,4,5,4,0)
                    return 'idle',seq[min(len(seq)-1,int((now-self.idle_started)/.26))]
                return self.idle_clip,self.sprites.index(self.idle_clip,(now-self.idle_started)*1000)
        if self.state=='idle' and self.store['cursor_follow'] and not self.sleeping:
            state,index=self.gaze()
            if state=='look':return 'look',index
        if self.state=='idle':
            if len(self.sprites.frames['idle'])>=10:
                return 'idle',self.sprites.index('idle',(now-self.state_started)*1000)
            return 'idle',0
        # Non-walking one-shot gestures settle on final frame; failed loops smoothly.
        if self.state in {'review','running','jumping','sitting','sleeping'}:
            total=sum(self.sprites.durations[self.state])
            return self.state,self.sprites.index(self.state,min(elapsed,max(0,total-1)))
        return self.state,self.sprites.index(self.state,elapsed)
