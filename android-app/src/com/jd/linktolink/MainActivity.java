package com.jd.linktolink;
import android.app.*;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.net.*;
import android.os.*;
import android.provider.Settings;
import android.speech.RecognizerIntent;
import android.view.*;
import android.widget.*;
import java.net.*;
import java.util.*;

public class MainActivity extends Activity{
    public static volatile String lastError="";
    TextView status,tokenView,ipView,accessView,logView,voiceView;
    boolean dark;
    int bg,card,ink,muted,accent;
    protected void onCreate(Bundle b){
        super.onCreate(b);
        if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},1);
        build();
    }
    protected void onResume(){super.onResume();refresh();}
    void colors(){
        dark=Store.dark(this);
        bg=dark?Color.parseColor("#17102B"):Color.parseColor("#F6F3FF");
        card=dark?Color.parseColor("#241845"):Color.WHITE;
        ink=dark?Color.WHITE:Color.parseColor("#1D1438");
        muted=dark?Color.parseColor("#B9AEE0"):Color.parseColor("#6B6390");
        accent=Color.parseColor("#7C4DFF");
    }
    GradientDrawable round(int color,float r){
        GradientDrawable g=new GradientDrawable();g.setColor(color);g.setCornerRadius(r);return g;
    }
    Button pill(String text,int color,int textColor){
        Button btn=new Button(this);btn.setText(text);btn.setTextColor(textColor);
        btn.setBackground(round(color,80));btn.setAllCaps(false);btn.setTextSize(16);
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.setMargins(0,10,0,10);btn.setLayoutParams(lp);
        return btn;
    }
    TextView label(String text,int size,int color,boolean bold){
        TextView t=new TextView(this);t.setText(text);t.setTextSize(size);t.setTextColor(color);
        if(bold)t.setTypeface(Typeface.DEFAULT_BOLD);return t;
    }
    void build(){
        colors();
        ScrollView sv=new ScrollView(this);sv.setBackgroundColor(bg);
        LinearLayout root=new LinearLayout(this);root.setOrientation(LinearLayout.VERTICAL);root.setPadding(48,64,48,64);
        sv.addView(root);
        root.addView(label("Link To Link",30,ink,true));
        root.addView(label("Android  -  v1.1 live  -  port 8766",14,muted,false));
        status=label("",16,ink,true);status.setPadding(0,32,0,8);root.addView(status);
        ipView=label("",14,muted,false);root.addView(ipView);
        accessView=label("",14,muted,false);root.addView(accessView);

        LinearLayout tokenCard=new LinearLayout(this);tokenCard.setOrientation(LinearLayout.VERTICAL);
        tokenCard.setBackground(round(card,48));tokenCard.setPadding(40,32,40,32);
        LinearLayout.LayoutParams tcp=new LinearLayout.LayoutParams(-1,-2);tcp.setMargins(0,32,0,16);tokenCard.setLayoutParams(tcp);
        tokenCard.addView(label("Your token (keep private)",13,muted,false));
        tokenView=label("",26,ink,true);tokenCard.addView(tokenView);
        Button regen=pill("Regenerate token",dark?Color.parseColor("#33235F"):Color.parseColor("#EDE7FF"),ink);
        regen.setOnClickListener(v->{Store.regen(this);refresh();toast("New token made. Old token stopped.");});
        tokenCard.addView(regen);
        root.addView(tokenCard);

        Button start=pill("Start Link",accent,Color.WHITE);
        start.setOnClickListener(v->{
            try{startForegroundService(new Intent(this,LinkService.class));toast("Link starting...");}
            catch(Exception e){lastError=e.getMessage();toast("Could not start: "+e.getMessage());}
            refreshSoon();
        });
        root.addView(start);
        Button stop=pill("Stop Link",dark?Color.parseColor("#33235F"):Color.parseColor("#EDE7FF"),ink);
        stop.setOnClickListener(v->{stopService(new Intent(this,LinkService.class));refreshSoon();});
        root.addView(stop);
        Button pause=pill("Pause / Resume",dark?Color.parseColor("#33235F"):Color.parseColor("#EDE7FF"),ink);
        pause.setOnClickListener(v->{Store.paused=!Store.paused;Store.log("pause",Store.paused?"paused":"resumed");refresh();});
        root.addView(pause);
        Button emergency=pill("Emergency disconnect",Color.parseColor("#D32F2F"),Color.WHITE);
        emergency.setOnClickListener(v->{
            stopService(new Intent(this,LinkService.class));Store.regen(this);Store.paused=false;
            toast("Disconnected. Token changed.");refreshSoon();
        });
        root.addView(emergency);

        Button access=pill("Enable Accessibility control",accent,Color.WHITE);
        access.setOnClickListener(v->{
            toast("Tap Link To Link Control, then turn it ON");
            try{startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));}
            catch(Exception e){toast("Open Settings > Accessibility manually");}
        });
        root.addView(access);
        root.addView(label("Accessibility is needed for tap, type, scroll and screenshots. Without it only device info works.",13,muted,false));

        root.addView(label("Live view + voice",20,ink,true));
        root.addView(label("Skydive-style: Sigma watches the live /stream and a purple ripple + cursor shows every tap on this phone. There is no Muse login inside this app - Sigma connects from chat with your token over Tailscale.",13,muted,false));
        Button overlay=pill("Allow overlay cursor (optional)",dark?Color.parseColor("#33235F"):Color.parseColor("#EDE7FF"),ink);
        overlay.setOnClickListener(v->{
            if(Settings.canDrawOverlays(this)){toast("Overlay already allowed");}
            else{
                toast("Allow Link To Link to display over other apps");
                try{startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,Uri.parse("package:"+getPackageName())));}
                catch(Exception e){toast("Open Settings > Apps > Link To Link > Display over other apps");}
            }
        });
        root.addView(overlay);
        Button voice=pill("Voice command - tap and speak",accent,Color.WHITE);
        voice.setOnClickListener(v->{
            Intent i=new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            i.putExtra(RecognizerIntent.EXTRA_PROMPT,"Say a command for Sigma");
            try{startActivityForResult(i,7);}
            catch(Exception e){toast("No speech recognizer on this phone");}
        });
        root.addView(voice);
        voiceView=label("Voice: nothing yet. Turn ON Voice command permission below so Sigma can read it.",13,muted,false);
        root.addView(voiceView);

        root.addView(label("Permissions",20,ink,true));
        for(int i=0;i<Store.PERMS.length;i++){
            String key=Store.PERMS[i];
            Switch sw=new Switch(this);sw.setText(Store.PERM_LABELS[i]);sw.setTextColor(ink);sw.setTextSize(16);
            sw.setChecked(Store.perm(this,key));sw.setPadding(0,16,0,16);
            sw.setOnCheckedChangeListener((v,checked)->Store.setPerm(this,key,checked));
            root.addView(sw);
        }
        Switch hands=new Switch(this);hands.setText("Hands-free (no approval each time)");hands.setTextColor(ink);hands.setTextSize(16);
        hands.setChecked(Store.handsFree(this));hands.setPadding(0,16,0,16);
        hands.setOnCheckedChangeListener((v,checked)->{Store.setHandsFree(this,checked);
            if(checked)toast("Hands-free ON: actions run without asking");});
        root.addView(hands);
        root.addView(label("Approvals are ON by default. Each action asks you with a notification. Timeout = deny.",13,muted,false));

        Button theme=pill(dark?"Light theme":"Dark purple theme",dark?Color.parseColor("#33235F"):Color.parseColor("#EDE7FF"),ink);
        theme.setOnClickListener(v->{Store.setDark(this,!dark);build();refresh();});
        root.addView(theme);

        root.addView(label("Activity",20,ink,true));
        logView=label("",13,muted,false);root.addView(logView);
        root.addView(label("Honest limits: live stream is MJPEG frames (about 5 fps at 720px), not WebRTC video - Android screenshot limits decide the speed. Secure screens (banking apps) can block screenshots. Typing needs a text field tapped first. Voice uses Android speech recognition on this phone; no microphone audio is streamed to Sigma. Keep Tailscale ON and never send a photo of your token publicly.",13,muted,false));
        setContentView(sv);
        refresh();
    }
    protected void onActivityResult(int req,int res,Intent data){
        super.onActivityResult(req,res,data);
        if(req==7&&res==RESULT_OK&&data!=null){
            ArrayList<String> heard=data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
            if(heard!=null&&!heard.isEmpty()){
                Store.lastVoice=heard.get(0);Store.lastVoiceAt=System.currentTimeMillis();
                Store.log("voice","command captured");
                toast("Voice command saved for Sigma");
            }
        }
        refresh();
    }
    void refreshSoon(){new Handler(Looper.getMainLooper()).postDelayed(this::refresh,1200);}
    void refresh(){
        if(status==null)return;
        status.setText(LinkService.running?(Store.paused?"Link ON - PAUSED":"Link ON"):"Link OFF");
        tokenView.setText(Store.token(this));
        ipView.setText("Address: "+ips()+"  :8766");
        accessView.setText(ControlService.instance!=null?"Accessibility: ON":"Accessibility: OFF - tap the purple button below");
        if(voiceView!=null)voiceView.setText(Store.lastVoice.isEmpty()
            ?"Voice: nothing yet. Turn ON Voice command permission below so Sigma can read it."
            :"Voice last command: \""+Store.lastVoice+"\"");
        StringBuilder sb=new StringBuilder();
        if(!lastError.isEmpty())sb.append(lastError).append("\n");
        synchronized(Store.audit){for(String s:Store.audit)sb.append(s).append("\n");}
        logView.setText(sb.length()==0?"No activity yet":sb.toString());
    }
    String ips(){
        List<String> out=new ArrayList<>();
        try{
            Enumeration<NetworkInterface> nis=NetworkInterface.getNetworkInterfaces();
            while(nis.hasMoreElements()){
                NetworkInterface ni=nis.nextElement();if(!ni.isUp()||ni.isLoopback())continue;
                Enumeration<InetAddress> as=ni.getInetAddresses();
                while(as.hasMoreElements()){InetAddress a=as.nextElement();
                    if(a instanceof Inet4Address)out.add(a.getHostAddress()+(a.getHostAddress().startsWith("100.")?" (Tailscale)":""));}
            }
        }catch(Exception ignored){}
        return out.isEmpty()?"no network":String.join(", ",out);
    }
    void toast(String s){Toast.makeText(this,s,Toast.LENGTH_LONG).show();}
}
