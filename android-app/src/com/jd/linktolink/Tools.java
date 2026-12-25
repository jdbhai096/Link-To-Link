package com.jd.linktolink;
import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.os.*;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import java.io.*;
import java.util.*;
import org.json.*;

public class Tools{
    public static final String[] NAMES={"device.info","device.stats","screen.size","screen.screenshot","screen.frame","screen.click","screen.tap","screen.long_press","screen.swipe","screen.scroll","screen.type","screen.paste_text","screen.key","screen.back","screen.home","screen.cursor_move","voice.last","apps.list","apps.open","windows.list","clipboard.get","clipboard.set","files.list","files.read","files.write","audit.recent"};
    static String permFor(String t){
        if(t.startsWith("device."))return "device";
        if(t.equals("screen.screenshot")||t.equals("screen.frame")||t.equals("screen.size")||t.equals("windows.list"))return "screen";
        if(t.startsWith("screen."))return "input";
        if(t.startsWith("apps."))return "apps";
        if(t.startsWith("clipboard."))return "clipboard";
        if(t.startsWith("files."))return "files";
        if(t.startsWith("voice."))return "voice";
        return "device";
    }
    public static JSONObject call(Context ctx,String tool,JSONObject a)throws Exception{
        if(Store.paused&&!tool.equals("device.info"))throw new Exception("paused");
        String perm=permFor(tool);
        if(!Store.perm(ctx,perm))throw new Exception("permission OFF: "+perm+" (turn it ON in Link To Link app)");
        JSONObject r=new JSONObject();
        ControlService cs=ControlService.instance;
        switch(tool){
        case "device.info":
            r.put("name",Build.MODEL);r.put("manufacturer",Build.MANUFACTURER);
            r.put("android",Build.VERSION.RELEASE);r.put("sdk",Build.VERSION.SDK_INT);
            r.put("app","Link To Link Android");r.put("version",LinkService.VERSION);
            r.put("stream","/stream");r.put("overlay",cs!=null&&cs.overlayReady());
            r.put("accessibility",cs!=null);r.put("paused",Store.paused);
            r.put("foreground",cs==null?"":cs.foregroundPackage());break;
        case "device.stats":{
            Intent bat=ctx.registerReceiver(null,new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            int lvl=bat==null?-1:bat.getIntExtra(BatteryManager.EXTRA_LEVEL,-1);
            int scale=bat==null?100:bat.getIntExtra(BatteryManager.EXTRA_SCALE,100);
            int status=bat==null?0:bat.getIntExtra(BatteryManager.EXTRA_STATUS,0);
            r.put("batteryPercent",scale>0?lvl*100/scale:-1);
            r.put("batteryCharging",status==BatteryManager.BATTERY_STATUS_CHARGING||status==BatteryManager.BATTERY_STATUS_FULL);
            ActivityManager am=(ActivityManager)ctx.getSystemService(Context.ACTIVITY_SERVICE);
            ActivityManager.MemoryInfo mi=new ActivityManager.MemoryInfo();am.getMemoryInfo(mi);
            r.put("ramUsedPercent",mi.totalMem>0?Math.round(100.0*(mi.totalMem-mi.availMem)/mi.totalMem):-1);
            File f=Environment.getDataDirectory();r.put("diskFreeGB",Math.round(f.getFreeSpace()/1e8)/10.0);
            r.put("diskTotalGB",Math.round(f.getTotalSpace()/1e8)/10.0);
            r.put("foreground",cs==null?"":cs.foregroundPackage());break;}
        case "screen.size":{int[] s=size(ctx);r.put("width",s[0]);r.put("height",s[1]);break;}
        case "screen.screenshot":case "screen.frame":{
            needCs(cs);
            int w=a.optInt("width",960);int q=a.optInt("quality",70);
            r.put("base64",cs.screenshotJpegBase64(w,q));r.put("mime","image/jpeg");
            r.put("ageMs",cs.frameAgeMs());r.put("captureMs",cs.lastCaptureMs);
            int[] s=size(ctx);r.put("width",s[0]);r.put("height",s[1]);
            r.put("foreground",cs.foregroundPackage());break;}
        case "screen.click":case "screen.tap":{needCs(cs);int[] s=size(ctx);
            r.put("ok",cs.tap((float)(a.optDouble("x",.5)*s[0]),(float)(a.optDouble("y",.5)*s[1]),80));break;}
        case "screen.long_press":{needCs(cs);int[] s=size(ctx);
            r.put("ok",cs.tap((float)(a.optDouble("x",.5)*s[0]),(float)(a.optDouble("y",.5)*s[1]),a.optLong("ms",800)));break;}
        case "screen.swipe":{needCs(cs);int[] s=size(ctx);
            r.put("ok",cs.swipe((float)(a.optDouble("x1",.5)*s[0]),(float)(a.optDouble("y1",.7)*s[1]),(float)(a.optDouble("x2",.5)*s[0]),(float)(a.optDouble("y2",.3)*s[1]),a.optLong("ms",350)));break;}
        case "screen.scroll":{needCs(cs);int[] s=size(ctx);double dy=a.optDouble("dy",-3);
            float y1=(float)(s[1]*(dy<0?0.75:0.30)),y2=(float)(s[1]*(dy<0?0.30:0.75));
            r.put("ok",cs.swipe(s[0]/2f,y1,s[0]/2f,y2,350));break;}
        case "screen.type":case "screen.paste_text":{needCs(cs);
            String text=a.optString("text","");
            boolean ok=cs.typeText(text);
            if(!ok){setClip(ctx,text);ok=cs.typeText("");}
            r.put("ok",ok);if(!ok)r.put("note","tap a text field first, then type");break;}
        case "screen.key":{needCs(cs);String k=a.optString("key","").toLowerCase(Locale.US);
            r.put("ok",global(cs,k));break;}
        case "screen.cursor_move":{needCs(cs);int[] s=size(ctx);
            cs.showCursor((float)(a.optDouble("x",.5)*s[0]),(float)(a.optDouble("y",.5)*s[1]));
            r.put("ok",true);break;}
        case "voice.last":
            r.put("text",Store.lastVoice);r.put("atMs",Store.lastVoiceAt);break;
        case "screen.back":needCs(cs);r.put("ok",cs.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK));break;
        case "screen.home":needCs(cs);r.put("ok",cs.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_HOME));break;
        case "apps.list":{JSONArray arr=new JSONArray();
            Intent i=new Intent(Intent.ACTION_MAIN);i.addCategory(Intent.CATEGORY_LAUNCHER);
            for(ResolveInfo ri:ctx.getPackageManager().queryIntentActivities(i,0)){
                JSONObject o=new JSONObject();o.put("name",ri.loadLabel(ctx.getPackageManager()).toString());
                o.put("package",ri.activityInfo.packageName);arr.put(o);}
            r.put("apps",arr);break;}
        case "apps.open":{String want=a.optString("name",a.optString("package",""));
            Intent launch=ctx.getPackageManager().getLaunchIntentForPackage(want);
            if(launch==null){
                Intent i=new Intent(Intent.ACTION_MAIN);i.addCategory(Intent.CATEGORY_LAUNCHER);
                for(ResolveInfo ri:ctx.getPackageManager().queryIntentActivities(i,0)){
                    if(ri.loadLabel(ctx.getPackageManager()).toString().equalsIgnoreCase(want)){
                        launch=ctx.getPackageManager().getLaunchIntentForPackage(ri.activityInfo.packageName);break;}}}
            if(launch==null)throw new Exception("app not found: "+want);
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);ctx.startActivity(launch);r.put("ok",true);break;}
        case "windows.list":{needCs(cs);JSONArray arr=new JSONArray();
            for(String s:cs.windowTitles())arr.put(s);r.put("windows",arr);break;}
        case "clipboard.get":{android.content.ClipboardManager cm=(android.content.ClipboardManager)ctx.getSystemService(Context.CLIPBOARD_SERVICE);
            ClipData cd=cm.getPrimaryClip();
            r.put("text",cd!=null&&cd.getItemCount()>0?String.valueOf(cd.getItemAt(0).coerceToText(ctx)):"");break;}
        case "clipboard.set":setClip(ctx,a.optString("text",""));r.put("ok",true);break;
        case "files.list":{File d=dir(ctx);JSONArray arr=new JSONArray();
            File[] fs=d.listFiles();if(fs!=null)for(File f:fs){JSONObject o=new JSONObject();o.put("name",f.getName());o.put("dir",f.isDirectory());o.put("size",f.length());arr.put(o);}
            r.put("files",arr);r.put("folder",d.getAbsolutePath());break;}
        case "files.read":{File f=safe(ctx,a.optString("name",""));
            if(f.length()>1048576)throw new Exception("file too large (1 MiB cap)");
            r.put("text",new String(readAll(f),"UTF-8"));break;}
        case "files.write":{File f=safe(ctx,a.optString("name",""));
            if(f.exists()&&!a.optBoolean("overwrite",false))throw new Exception("exists; pass overwrite:true");
            String text=a.optString("text","");if(text.length()>1048576)throw new Exception("too large (1 MiB cap)");
            FileOutputStream o=new FileOutputStream(f);o.write(text.getBytes("UTF-8"));o.close();r.put("ok",true);break;}
        case "audit.recent":r.put("entries",Store.auditJson());break;
        default:throw new Exception("unknown tool: "+tool);
        }
        return r;
    }
    static void needCs(ControlService cs)throws Exception{
        if(cs==null)throw new Exception("Accessibility is OFF. Open Link To Link app and enable Link To Link Control in Accessibility settings.");
    }
    static boolean global(ControlService cs,String k){
        int act;
        switch(k){
            case "back":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK;break;
            case "home":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_HOME;break;
            case "recents":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_RECENTS;break;
            case "notifications":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS;break;
            case "quicksettings":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS;break;
            case "lock":act=android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_LOCK_SCREEN;break;
            default:return false;
        }
        return cs.performGlobalAction(act);
    }
    static int[] size(Context ctx){
        WindowManager wm=(WindowManager)ctx.getSystemService(Context.WINDOW_SERVICE);
        DisplayMetrics dm=new DisplayMetrics();
        if(Build.VERSION.SDK_INT>=30){android.graphics.Rect b=wm.getCurrentWindowMetrics().getBounds();return new int[]{b.width(),b.height()};}
        wm.getDefaultDisplay().getRealMetrics(dm);return new int[]{dm.widthPixels,dm.heightPixels};
    }
    static void setClip(Context ctx,String text){
        android.content.ClipboardManager cm=(android.content.ClipboardManager)ctx.getSystemService(Context.CLIPBOARD_SERVICE);
        cm.setPrimaryClip(ClipData.newPlainText("l2l",text));
    }
    static File dir(Context ctx){File d=new File(ctx.getExternalFilesDir(null),"Link2LinkFiles");d.mkdirs();return d;}
    static File safe(Context ctx,String name)throws Exception{
        if(name==null||name.isEmpty())throw new Exception("file name required");
        File d=dir(ctx);File f=new File(d,name);
        if(!f.getCanonicalPath().startsWith(d.getCanonicalPath()+File.separator))throw new Exception("path not allowed");
        return f;
    }
    static byte[] readAll(File f)throws Exception{
        FileInputStream in=new FileInputStream(f);ByteArrayOutputStream o=new ByteArrayOutputStream();
        byte[] buf=new byte[8192];int n;while((n=in.read(buf))>0)o.write(buf,0,n);in.close();return o.toByteArray();
    }
}
