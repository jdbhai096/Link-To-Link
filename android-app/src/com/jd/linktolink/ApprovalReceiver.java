package com.jd.linktolink;
import android.content.*;
import android.app.NotificationManager;
public class ApprovalReceiver extends BroadcastReceiver{
    public void onReceive(Context c,Intent i){
        String id=i.getStringExtra("id");boolean ok=i.getBooleanExtra("ok",false);
        Store.resolve(id,ok);
        ((NotificationManager)c.getSystemService(Context.NOTIFICATION_SERVICE)).cancel(id.hashCode());
        Store.log("approval",ok?"approved":"denied");
    }
}
