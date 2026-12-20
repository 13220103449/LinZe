package cn.linze.pilot;

import android.app.*;
import android.os.*;
import android.content.*;
import android.util.Base64;
import java.net.URL;
import java.io.*;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

public class Live extends Service {
 static volatile boolean enabled;
 volatile boolean stopped;
 volatile HttpsURLConnection current;
 Thread worker;
 public IBinder onBind(Intent i){return null;}
 public void onTimeout(int id,int type){stopSelf();}
 public void onDestroy(){
  enabled=false;stopped=true;
  if(worker!=null)worker.interrupt();
  super.onDestroy();
 }
 public int onStartCommand(Intent intent,int flags,int id){
  if(intent!=null&&"stop".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
  if(worker!=null)return START_NOT_STICKY;
  NotificationManager nm=getSystemService(NotificationManager.class);
  nm.createNotificationChannel(new NotificationChannel("watch","即时连接",2));
  nm.createNotificationChannel(new NotificationChannel("jobs","任务更新",3));
  PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE);
  PendingIntent end=PendingIntent.getService(this,1,new Intent(this,Live.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE);
  startForeground(12,new Notification.Builder(this,"watch").setSmallIcon(android.R.drawable.ic_dialog_info)
    .setContentTitle("林泽 · 即时提醒已开启").setContentText("通过你的服务器接收更新").setContentIntent(open)
    .addAction(new Notification.Action.Builder(null,"停止连接",end).build()).setOngoing(true).build());
  enabled=true;
  getSystemService(android.app.job.JobScheduler.class).cancel(11);
  android.widget.Toast.makeText(this,"即时提醒已开启，通知栏可停止连接",android.widget.Toast.LENGTH_LONG).show();
  worker=new Thread(()->{
   SharedPreferences p=getSharedPreferences("device",0);
   String host=p.getString("host",""),secret=p.getString("token","");
   long cursor=p.getLong("cursor",-1);
   int delay=1;
   try{
    Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
    cipher.init(Cipher.DECRYPT_MODE,Main.key(),new GCMParameterSpec(128,Base64.decode(p.getString("iv",""),2)));
    cipher.updateAAD(host.getBytes("UTF-8"));
    String token=new String(cipher.doFinal(Base64.decode(secret,2)),"UTF-8");
    while(!stopped&&secret.equals(p.getString("token",""))){
     try{
      HttpsURLConnection c=(HttpsURLConnection)new URL(host+"/events").openConnection();
      current=c;
      c.setInstanceFollowRedirects(false);c.setConnectTimeout(8000);c.setReadTimeout(30000);
      c.setRequestMethod("POST");c.setDoOutput(true);
      c.setRequestProperty("Authorization","Bearer "+token);
      c.setRequestProperty("Content-Type","application/json");
      try(OutputStream out=c.getOutputStream()){out.write(new JSONObject().put("after",cursor).toString().getBytes("UTF-8"));}
      int status=c.getResponseCode();
      if(status==401||status==403||status==404)break;
      if(status!=200)throw new IOException();
      ByteArrayOutputStream b=new ByteArrayOutputStream();
      try(InputStream in=c.getInputStream()){int ch;while((ch=in.read())!=-1){if(b.size()>512)throw new IOException();b.write(ch);}}
      long next=new JSONObject(b.toString("UTF-8")).getLong("seq");
      if(stopped||!secret.equals(p.getString("token","")))break;
      if(cursor>=0&&next>cursor&&next>p.getLong("cursor",-1)){
       nm.notify(11,new Notification.Builder(this,"jobs").setSmallIcon(android.R.drawable.ic_dialog_info)
        .setContentTitle("林泽").setContentText("有新的提醒或任务进展").setAutoCancel(true).setContentIntent(open).build());
      }
      cursor=next;p.edit().putLong("cursor",cursor).apply();delay=1;
     }catch(IOException e){Thread.sleep(delay*1000L);delay=Math.min(60,delay*2);}
     finally{if(current!=null)current.disconnect();current=null;}
    }
   }catch(Exception ignored){}finally{if(!stopped)stopSelf();}
  });
  worker.start();return START_NOT_STICKY;
 }
}
