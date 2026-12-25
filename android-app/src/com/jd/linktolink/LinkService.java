package com.jd.linktolink;
import android.app.*;
import android.content.*;
import android.os.*;
import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import org.json.*;

public class LinkService extends Service{
    public static volatile boolean running=false;
    public static final String VERSION="1.1";
    ServerSocket server;Thread thread;ExecutorService pool=Executors.newCachedThreadPool();
    static final Map<String,int[]> fails=new ConcurrentHashMap<>(); // ip -> [count, lockUntilSec]
    static final AtomicInteger streamClients=new AtomicInteger(0);
    static final int MAX_STREAM_CLIENTS=2;
    public IBinder onBind(Intent i){return null;}
    public int onStartCommand(Intent intent,int flags,int startId){
        try{
            startForeground(1,notif("Link is ON - port 8766 - live stream ready"));
            if(server==null||server.isClosed()){
                server=new ServerSocket(8766);
                thread=new Thread(this::loop);thread.setDaemon(true);thread.start();
            }
            running=true;Store.paused=false;Store.log("server","started v"+VERSION);
        }catch(Exception e){
            Store.log("server","FAILED: "+e.getMessage());
            MainActivity.lastError="Could not start: "+e.getMessage();
            stopSelf();
        }
        return START_STICKY;
    }
    Notification notif(String text){
        NotificationManager nm=(NotificationManager)getSystemService(NOTIFICATION_SERVICE);
        nm.createNotificationChannel(new NotificationChannel("l2l","Link To Link",NotificationManager.IMPORTANCE_LOW));
        nm.createNotificationChannel(new NotificationChannel("l2l_approve","Approvals",NotificationManager.IMPORTANCE_HIGH));
        PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this,"l2l").setContentTitle("Link To Link").setContentText(text)
            .setSmallIcon(android.R.drawable.ic_dialog_info).setContentIntent(open).setOngoing(true).build();
    }
    void loop(){
        while(server!=null&&!server.isClosed()){
            try{Socket s=server.accept();pool.execute(()->handle(s));}
            catch(Exception e){if(server!=null&&!server.isClosed())Store.log("server","accept error");}
        }
    }
    void handle(Socket s){
        try{
            s.setTcpNoDelay(true);
            s.setSoTimeout(30000);
            BufferedReader in=new BufferedReader(new InputStreamReader(s.getInputStream(),"UTF-8"));
            String line=in.readLine();if(line==null){s.close();return;}
            String[] parts=line.split(" ");String method=parts[0],rawPath=parts.length>1?parts[1]:"/";
            String path=rawPath,query="";
            int qi=rawPath.indexOf('?');
            if(qi>=0){path=rawPath.substring(0,qi);query=rawPath.substring(qi+1);}
            Map<String,String> h=new HashMap<>();int len=0;
            while((line=in.readLine())!=null&&!line.isEmpty()){
                int i=line.indexOf(':');if(i>0)h.put(line.substring(0,i).trim().toLowerCase(Locale.US),line.substring(i+1).trim());
            }
            if(h.containsKey("content-length"))len=Integer.parseInt(h.get("content-length"));
            char[] buf=new char[Math.min(len,2_000_000)];int read=0;
            while(read<buf.length){int n=in.read(buf,read,buf.length-read);if(n<0)break;read+=n;}
            String body=new String(buf,0,read);
            String ip=s.getInetAddress().getHostAddress();

            // Live MJPEG stream (Skydive-style): token header auth, Screen
            // permission, pause gate, one approval per connection unless
            // hands-free. Token is never accepted in the URL.
            if(path.equals("/stream")){
                if(!auth(ip,h.get("x-bridge-token"))){sendJson(s,401,"bad or missing token");return;}
                if(Store.paused){sendJson(s,423,"paused");return;}
                if(!Store.perm(this,"screen")){sendJson(s,403,"permission OFF: screen (turn it ON in Link To Link app)");return;}
                if(ControlService.instance==null){sendJson(s,503,"Accessibility is OFF. Enable Link To Link Control in Accessibility settings.");return;}
                if(streamClients.get()>=MAX_STREAM_CLIENTS){sendJson(s,429,"stream client limit (2)");return;}
                if(!Store.handsFree(this)&&!approve("screen.stream (live view)")){sendJson(s,403,"denied by user / approval timeout");return;}
                stream(s,query);
                return;
            }

            int code=200;JSONObject out=new JSONObject();
            if(path.equals("/health")){
                out.put("ok",true);out.put("app","Link To Link Android");out.put("version",VERSION);
                out.put("paused",Store.paused);out.put("stream","/stream");out.put("streamClients",streamClients.get());
            }else{
                if(!auth(ip,h.get("x-bridge-token"))){code=401;out.put("error","bad or missing token");}
                else if(path.equals("/tools")){
                    JSONArray arr=new JSONArray();for(String t:Tools.NAMES)arr.put(t);out.put("tools",arr);
                }else if(path.equals("/tools/call")&&method.equals("POST")){
                    JSONObject req=new JSONObject(body.isEmpty()?"{}":body);
                    String tool=req.optString("tool",req.optString("name",""));
                    JSONObject args=req.optJSONObject("arguments");if(args==null)args=req.optJSONObject("args");if(args==null)args=new JSONObject();
                    try{
                        if(!tool.equals("device.info")&&!Store.handsFree(this)&&!approve(tool))throw new Exception("denied by user / approval timeout");
                        JSONObject res=Tools.call(this,tool,args);
                        out.put("tool",tool);out.put("result",res);Store.log(tool,"ok");
                    }catch(Exception e){code=400;out.put("error",e.getMessage());Store.log(tool,"error: "+e.getMessage());}
                }else{code=404;out.put("error","not found");}
            }
            byte[] bytes=out.toString().getBytes("UTF-8");
            OutputStream o=s.getOutputStream();
            o.write(("HTTP/1.1 "+code+" OK\r\nContent-Type: application/json\r\nContent-Length: "+bytes.length+"\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
            o.write(bytes);o.flush();s.close();
        }catch(Exception ignored){try{s.close();}catch(Exception e){}}
    }
    void sendJson(Socket s,int code,String error){
        try{
            JSONObject out=new JSONObject();out.put("error",error);
            byte[] bytes=out.toString().getBytes("UTF-8");
            OutputStream o=s.getOutputStream();
            o.write(("HTTP/1.1 "+code+" Error\r\nContent-Type: application/json\r\nContent-Length: "+bytes.length+"\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
            o.write(bytes);o.flush();s.close();
        }catch(Exception ignored){}
    }
    void stream(Socket s,String query){
        Map<String,String> q=new HashMap<>();
        for(String kv:query.split("&")){
            int i=kv.indexOf('=');if(i>0)q.put(kv.substring(0,i),kv.substring(i+1));
        }
        int width=clamp(parseInt(q.get("width"),720),320,1440);
        int quality=clamp(parseInt(q.get("quality"),55),20,95);
        int fps=clamp(parseInt(q.get("fps"),5),1,10);
        long intervalMs=1000L/fps;
        streamClients.incrementAndGet();
        Store.log("screen.stream","started "+width+"px q"+quality+" "+fps+"fps");
        try{
            s.setSoTimeout(0);
            OutputStream o=new BufferedOutputStream(s.getOutputStream(),65536);
            o.write(("HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace; boundary=frame\r\n"
                +"Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
            o.flush();
            int sent=0;
            while(running&&!Store.paused&&!s.isClosed()){
                long t0=System.currentTimeMillis();
                ControlService cs=ControlService.instance;
                if(cs==null)break;
                try{
                    byte[] jpeg=cs.screenshotJpegBytes(width,quality);
                    o.write(("--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "+jpeg.length+"\r\n\r\n").getBytes("UTF-8"));
                    o.write(jpeg);o.write("\r\n".getBytes("UTF-8"));o.flush();
                    sent++;
                }catch(Exception captureError){
                    // Secure screen / transient failure: wait and retry,
                    // never send an old frame as if it were live.
                    Thread.sleep(500);
                }
                long wait=intervalMs-(System.currentTimeMillis()-t0);
                if(wait>0)Thread.sleep(wait);
            }
            Store.log("screen.stream","ended after "+sent+" frames");
        }catch(Exception ignored){
            Store.log("screen.stream","client disconnected");
        }finally{
            streamClients.decrementAndGet();
            try{s.close();}catch(Exception ignored){}
        }
    }
    static int parseInt(String v,int dflt){try{return Integer.parseInt(v);}catch(Exception e){return dflt;}}
    static int clamp(int v,int lo,int hi){return Math.max(lo,Math.min(hi,v));}
    boolean auth(String ip,String token){
        long now=System.currentTimeMillis()/1000;
        int[] f=fails.get(ip);
        if(f!=null&&f[1]>now)return false;
        if(Store.tokenOk(this,token)){fails.remove(ip);return true;}
        int count=(f==null?0:f[0])+1;
        fails.put(ip,new int[]{count,count>=5?(int)(now+300):0});
        Store.log("auth","wrong token from "+ip);
        return false;
    }
    boolean approve(String tool)throws Exception{
        String id=Store.newApproval();
        Intent okI=new Intent(this,ApprovalReceiver.class);okI.putExtra("id",id);okI.putExtra("ok",true);
        Intent noI=new Intent(this,ApprovalReceiver.class);noI.putExtra("id",id);noI.putExtra("ok",false);
        PendingIntent okP=PendingIntent.getBroadcast(this,id.hashCode(),okI,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent noP=PendingIntent.getBroadcast(this,id.hashCode()+1,noI,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent open=PendingIntent.getActivity(this,2,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE);
        Notification n=new Notification.Builder(this,"l2l_approve")
            .setContentTitle("Link To Link approval").setContentText("Allow: "+tool+" ?")
            .setSmallIcon(android.R.drawable.ic_dialog_alert).setContentIntent(open)
            .addAction(new Notification.Action.Builder(null,"Approve",okP).build())
            .addAction(new Notification.Action.Builder(null,"Deny",noP).build())
            .setAutoCancel(true).build();
        ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).notify(id.hashCode(),n);
        try{
            Boolean r=Store.pending.get(id).get(60,TimeUnit.SECONDS);
            return Boolean.TRUE.equals(r);
        }catch(TimeoutException e){Store.pending.remove(id);return false;}
    }
    public void onDestroy(){
        running=false;
        try{if(server!=null)server.close();}catch(Exception ignored){}
        pool.shutdownNow();Store.log("server","stopped");
        super.onDestroy();
    }
}
