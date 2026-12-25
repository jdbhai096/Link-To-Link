package com.jd.linktolink;
import android.accessibilityservice.*;
import android.content.*;
import android.graphics.*;
import android.os.*;
import android.provider.Settings;
import android.util.Base64;
import android.view.*;
import android.view.accessibility.*;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

public class ControlService extends AccessibilityService{
    public static volatile ControlService instance;
    final Handler main=new Handler(Looper.getMainLooper());
    // Last-frame cache: screen.frame reuses a frame younger than 150ms instead
    // of paying a second takeScreenshot; older frames are always recaptured,
    // so a stale frame is never served as live.
    volatile byte[] cacheBytes;volatile long cacheAt=0;volatile int cacheW=-1,cacheQ=-1;
    public volatile long lastCaptureMs=-1;

    protected void onServiceConnected(){instance=this;Store.log("accessibility","connected");}
    public void onAccessibilityEvent(AccessibilityEvent e){}
    public void onInterrupt(){}
    public boolean onUnbind(Intent i){instance=null;hideOverlay();return super.onUnbind(i);}

    // ---------- gestures (with visible Skydive-style indicator) ----------
    public boolean tap(float x,float y,long holdMs){
        showTap(x,y);
        Path p=new Path();p.moveTo(x,y);
        GestureDescription g=new GestureDescription.Builder().addStroke(new GestureDescription.StrokeDescription(p,0,Math.max(1,holdMs))).build();
        return dispatchSync(g);
    }
    public boolean swipe(float x1,float y1,float x2,float y2,long ms){
        showTap(x1,y1);
        Path p=new Path();p.moveTo(x1,y1);p.lineTo(x2,y2);
        GestureDescription g=new GestureDescription.Builder().addStroke(new GestureDescription.StrokeDescription(p,0,Math.max(50,ms))).build();
        boolean ok=dispatchSync(g);showTap(x2,y2);return ok;
    }
    boolean dispatchSync(GestureDescription g){
        CompletableFuture<Boolean> f=new CompletableFuture<>();
        boolean sent=dispatchGesture(g,new GestureResultCallback(){
            public void onCompleted(GestureDescription gd){f.complete(true);}
            public void onCancelled(GestureDescription gd){f.complete(false);}
        },null);
        if(!sent)return false;
        try{return f.get(5,TimeUnit.SECONDS);}catch(Exception e){return false;}
    }

    // ---------- overlay cursor / tap ripple ----------
    // Tries TYPE_ACCESSIBILITY_OVERLAY first (no extra grant needed for an
    // accessibility service); falls back to TYPE_APPLICATION_OVERLAY when JD
    // has granted "display over other apps". The overlay is never touchable,
    // so it can never eat a tap. If neither is allowed it silently no-ops
    // and control still works.
    View overlay;WindowManager wm;float ovX=-1,ovY=-1;long ovAt=0;boolean ovTap=false;
    public boolean overlayReady(){
        return Build.VERSION.SDK_INT>=26; // accessibility overlay exists API 26+
    }
    public void showCursor(float x,float y){ovX=x;ovY=y;ovTap=false;ovAt=System.currentTimeMillis();postOverlay(2500);}
    public void showTap(float x,float y){ovX=x;ovY=y;ovTap=true;ovAt=System.currentTimeMillis();postOverlay(700);}
    void postOverlay(long hideAfterMs){
        main.post(()->{
            try{
                if(wm==null)wm=(WindowManager)getSystemService(WINDOW_SERVICE);
                if(overlay==null){
                    overlay=new View(this){
                        protected void onDraw(Canvas c){
                            super.onDraw(c);
                            if(ovX<0)return;
                            long age=System.currentTimeMillis()-ovAt;
                            Paint ring=new Paint(Paint.ANTI_ALIAS_FLAG);
                            ring.setStyle(Paint.Style.STROKE);ring.setStrokeWidth(6);
                            ring.setColor(Color.parseColor("#7C4DFF"));
                            Paint dot=new Paint(Paint.ANTI_ALIAS_FLAG);
                            dot.setColor(Color.parseColor("#FFD54F"));
                            if(ovTap){
                                float t=Math.min(1f,age/600f);
                                ring.setAlpha((int)(255*(1-t)));
                                c.drawCircle(ovX,ovY,24+70*t,ring);
                                c.drawCircle(ovX,ovY,14,dot);
                            }else{
                                // cursor: ring + centre dot + small tail
                                c.drawCircle(ovX,ovY,26,ring);
                                c.drawCircle(ovX,ovY,9,dot);
                                ring.setStrokeWidth(5);
                                c.drawLine(ovX+18,ovY+18,ovX+44,ovY+44,ring);
                            }
                        }
                    };
                    WindowManager.LayoutParams lp=new WindowManager.LayoutParams(
                        WindowManager.LayoutParams.MATCH_PARENT,WindowManager.LayoutParams.MATCH_PARENT,
                        WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE|WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                            |WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                        PixelFormat.TRANSLUCENT);
                    try{wm.addView(overlay,lp);}
                    catch(Exception e){
                        if(Settings.canDrawOverlays(this)){
                            lp.type=WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY;
                            wm.addView(overlay,lp);
                        }else{overlay=null;return;}
                    }
                }
                overlay.invalidate();
                // animate the ripple, then hide
                for(int i=1;i<=6;i++)main.postDelayed(()->{if(overlay!=null)overlay.invalidate();},i*100L);
                main.removeCallbacks(hideRunnable);
                main.postDelayed(hideRunnable,hideAfterMs);
            }catch(Exception ignored){}
        });
    }
    final Runnable hideRunnable=this::hideOverlay;
    void hideOverlay(){
        main.post(()->{
            try{if(overlay!=null&&wm!=null)wm.removeView(overlay);}catch(Exception ignored){}
            overlay=null;
        });
    }

    // ---------- frame capture (faster path for /stream + screen.frame) ----------
    public byte[] screenshotJpegBytes(int width,int quality)throws Exception{
        long now=System.currentTimeMillis();
        if(cacheBytes!=null&&cacheW==width&&cacheQ==quality&&now-cacheAt<150)return cacheBytes;
        if(Build.VERSION.SDK_INT<30)throw new Exception("screenshot needs Android 11+");
        long t0=System.currentTimeMillis();
        CompletableFuture<ScreenshotResult> f=new CompletableFuture<>();
        takeScreenshot(android.view.Display.DEFAULT_DISPLAY,getMainExecutor(),new TakeScreenshotCallback(){
            public void onSuccess(ScreenshotResult r){f.complete(r);}
            public void onFailure(int code){f.completeExceptionally(new Exception("screenshot blocked, code "+code+" (secure screen?)"));}
        });
        ScreenshotResult r=f.get(10,TimeUnit.SECONDS);
        Bitmap bmp=null,scaled=null;
        try{
            bmp=Bitmap.wrapHardwareBuffer(r.getHardwareBuffer(),r.getColorSpace());
            if(bmp==null)throw new Exception("empty screenshot");
            bmp=bmp.copy(Bitmap.Config.ARGB_8888,false);
            Bitmap use=bmp;
            if(width>0&&bmp.getWidth()>width){
                int h=(int)((long)bmp.getHeight()*width/bmp.getWidth());
                scaled=Bitmap.createScaledBitmap(bmp,width,Math.max(1,h),true);
                use=scaled;
            }
            ByteArrayOutputStream out=new ByteArrayOutputStream();
            use.compress(Bitmap.CompressFormat.JPEG,Math.max(20,Math.min(95,quality)),out);
            byte[] bytes=out.toByteArray();
            cacheBytes=bytes;cacheAt=System.currentTimeMillis();cacheW=width;cacheQ=quality;
            lastCaptureMs=cacheAt-t0;
            return bytes;
        }finally{
            try{r.getHardwareBuffer().close();}catch(Exception ignored){}
            if(scaled!=null)scaled.recycle();
            if(bmp!=null)bmp.recycle();
        }
    }
    public String screenshotJpegBase64(int width,int quality)throws Exception{
        return Base64.encodeToString(screenshotJpegBytes(width,quality),Base64.NO_WRAP);
    }
    public long frameAgeMs(){return cacheAt==0?-1:System.currentTimeMillis()-cacheAt;}

    public boolean typeText(String text){
        AccessibilityNodeInfo root=getRootInActiveWindow();
        AccessibilityNodeInfo focus=root==null?null:root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if(focus!=null){
            CharSequence cur=focus.getText();
            String next=(cur==null?"":cur.toString())+text;
            Bundle b=new Bundle();b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,next);
            if(focus.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,b))return true;
            if(focus.performAction(AccessibilityNodeInfo.ACTION_PASTE))return true;
        }
        return false;
    }
    public List<String> windowTitles(){
        List<String> out=new ArrayList<>();
        try{for(AccessibilityWindowInfo w:getWindows()){
            AccessibilityNodeInfo r=w.getRoot();
            out.add((w.getTitle()==null?"":w.getTitle().toString())+" | "+(r==null?"":r.getPackageName()));
        }}catch(Exception ignored){}
        return out;
    }
    public String foregroundPackage(){
        AccessibilityNodeInfo r=getRootInActiveWindow();
        return r==null||r.getPackageName()==null?"":r.getPackageName().toString();
    }
}
