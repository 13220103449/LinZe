package cn.linze.pilot;

import android.app.*;
import android.app.job.*;
import android.content.*;
import android.util.Base64;
import java.net.URL;
import java.io.*;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

public class Updates extends JobService {
 private volatile HttpsURLConnection active;
 private volatile boolean stopped;
 public boolean onStopJob(JobParameters p){
  stopped=true;
  HttpsURLConnection c=active;
  if(c!=null)c.disconnect();
  return false;
 }
 public boolean onStartJob(JobParameters p){
  stopped=false;
  new Thread(()->{
   try{checkUpdates();}catch(Exception ignored){}finally{
    if(active!=null)active.disconnect();
    active=null;
    if(!stopped)jobFinished(p,false);
   }
  }).start();
  return true;
 }
 void checkUpdates()throws Exception{
  SharedPreferences prefs=getSharedPreferences("device",0);
  String host=prefs.getString("host",""),secret=prefs.getString("token","");
  if(host.isEmpty()||secret.isEmpty())return;
  Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
  cipher.init(Cipher.DECRYPT_MODE,Main.key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),2)));
  cipher.updateAAD(host.getBytes("UTF-8"));
  String token=new String(cipher.doFinal(Base64.decode(secret,2)),"UTF-8");
  HttpsURLConnection c=(HttpsURLConnection)new URL(host+"/history").openConnection();
  active=c;
  c.setInstanceFollowRedirects(false);c.setConnectTimeout(8000);c.setReadTimeout(15000);
  c.setRequestMethod("POST");c.setDoOutput(true);
  c.setRequestProperty("Authorization","Bearer "+token);
  c.setRequestProperty("Content-Type","application/json");
  try(OutputStream out=c.getOutputStream()){out.write("{}".getBytes("UTF-8"));}
  if(c.getResponseCode()!=200)return;
  ByteArrayOutputStream buf=new ByteArrayOutputStream();
  try(InputStream in=c.getInputStream()){
   byte[] b=new byte[8192];int n;
   while((n=in.read(b))!=-1){buf.write(b,0,n);if(buf.size()>5000000)return;}
  }
  JSONObject payload=new JSONObject(buf.toString("UTF-8"));
  JSONArray list=payload.getJSONArray("messages");
  long cursor=payload.optLong("alertSeq",-1);
  String seen=prefs.getString("seen","");
  StringBuilder next=new StringBuilder();
  boolean changed=cursor>prefs.getLong("cursor",cursor);
  for(int i=0;i<list.length();i++){
   JSONObject msg=list.getJSONObject(i);
   if(msg.optString("text").startsWith("任务 ")&&msg.optString("status").matches("completed|failed|paused|interrupted|planned")){
    String mark=msg.getString("id")+":"+msg.getString("status")+";";
    next.append(mark);if(!seen.contains(mark))changed=true;
   }
  }
  if(stopped||!secret.equals(prefs.getString("token","")))return;
  if(changed&&prefs.contains("seen")){
   NotificationManager nm=getSystemService(NotificationManager.class);
   if(!nm.areNotificationsEnabled())return;
   nm.createNotificationChannel(new NotificationChannel("jobs","任务更新",3));
   PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,Main.class),PendingIntent.FLAG_IMMUTABLE);
   nm.notify(11,new Notification.Builder(this,"jobs").setSmallIcon(android.R.drawable.ic_dialog_info)
     .setContentTitle("林泽").setContentText("有新提醒或任务进展，点击查看").setContentIntent(open).setAutoCancel(true).build());
  }
  prefs.edit().putString("seen",next.toString()).putLong("cursor",cursor).apply();
 }
}
