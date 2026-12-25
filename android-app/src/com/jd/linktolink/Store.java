package com.jd.linktolink;
import android.content.*;
import java.security.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

public class Store {
    public static final String[] PERMS={"device","screen","input","apps","clipboard","files","voice"};
    public static final String[] PERM_LABELS={"Device Info","Screen view (live stream)","Tap / Type / Scroll","Apps","Clipboard","Files","Voice command"};
    static SharedPreferences p(Context c){return c.getSharedPreferences("l2l",Context.MODE_PRIVATE);}
    public static String token(Context c){
        String t=p(c).getString("token",null);
        if(t==null){t=gen();p(c).edit().putString("token",t).apply();}
        return t;
    }
    public static String regen(Context c){String t=gen();p(c).edit().putString("token",t).apply();return t;}
    static String gen(){
        String chars="ABCDEFGHJKLMNPQRSTUVWXYZ23456789";SecureRandom r=new SecureRandom();StringBuilder s=new StringBuilder();
        for(int i=0;i<12;i++){if(i==4||i==8)s.append('-');s.append(chars.charAt(r.nextInt(chars.length())));}
        return s.toString();
    }
    public static boolean tokenOk(Context c,String given){
        if(given==null)return false;
        return MessageDigest.isEqual(token(c).getBytes(),given.trim().getBytes());
    }
    public static boolean perm(Context c,String k){
        return p(c).getBoolean("perm_"+k,k.equals("device"));
    }
    public static void setPerm(Context c,String k,boolean v){p(c).edit().putBoolean("perm_"+k,v).apply();}
    public static boolean handsFree(Context c){return p(c).getBoolean("handsfree",false);}
    public static void setHandsFree(Context c,boolean v){p(c).edit().putBoolean("handsfree",v).apply();}
    public static boolean dark(Context c){return p(c).getBoolean("dark",true);}
    public static void setDark(Context c,boolean v){p(c).edit().putBoolean("dark",v).apply();}
    public static volatile boolean paused=false;
    public static volatile String lastVoice="";public static volatile long lastVoiceAt=0;
    public static final List<String> audit=Collections.synchronizedList(new ArrayList<>());
    public static void log(String tool,String result){
        String line=new java.text.SimpleDateFormat("HH:mm:ss",Locale.US).format(new Date())+"  "+tool+"  "+result;
        synchronized(audit){audit.add(0,line);while(audit.size()>100)audit.remove(audit.size()-1);}
    }
    public static JSONArray auditJson(){JSONArray a=new JSONArray();synchronized(audit){for(String s:audit)a.put(s);}return a;}
    // Approvals
    public static final Map<String,CompletableFuture<Boolean>> pending=new ConcurrentHashMap<>();
    public static String newApproval(){String id=UUID.randomUUID().toString();pending.put(id,new CompletableFuture<>());return id;}
    public static void resolve(String id,boolean ok){CompletableFuture<Boolean>f=pending.remove(id);if(f!=null)f.complete(ok);}
}
