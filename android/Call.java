package cn.linze.pilot;

import android.app.*;
import android.os.*;
import android.content.*;
import android.media.*;
import android.speech.*;
import android.speech.tts.*;
import android.util.Base64;
import java.net.URL;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;
import org.json.*;

public final class Call extends Service {
 static volatile Call active;
 static String lastError="";
 final Handler ui=new Handler(Looper.getMainLooper());
 final ExecutorService net=Executors.newSingleThreadExecutor();
 final Conversation dialogue=new Conversation();
 long start;
 String state="准备通话",caption="",speaking="",host,key;
 String chat="";
 boolean paused,ready,closed,allowOverlap;
 volatile boolean ended;
 volatile int round;int misses;
 SpeechRecognizer mic;
 TextToSpeech tts;
 AudioManager audio;
 AudioFocusRequest focus;
 volatile HttpsURLConnection current;
 Notification note;
 boolean registered,watchingDevices;
 final AudioDeviceCallback devices=new AudioDeviceCallback(){
  public void onAudioDevicesRemoved(AudioDeviceInfo[] removed){
   if(closed||paused||!ready)return;
   for(AudioDeviceInfo d:removed){
    if(d.isSink()&&Conversation.headset(d.getType())){
     pause();caption="耳机已断开，确认周围环境后再继续";return;
    }
   }
  }
 };
 final BroadcastReceiver unplug=new BroadcastReceiver(){
  public void onReceive(Context context,Intent i){
   if(!closed&&!paused&&ready&&AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(i.getAction())){
    pause();caption="耳机已断开，确认周围环境后再继续";
   }
  }
 };
 static void settings(TextToSpeech voice,String name,int speed){
  voice.setLanguage(Locale.CHINESE);
  if(!name.isEmpty()){
   Set<Voice> choices=voice.getVoices();
   if(choices!=null)for(Voice v:choices)if(v!=null&&name.equals(v.getName())){voice.setVoice(v);break;}
  }
  voice.setSpeechRate((7+Math.max(0,Math.min(10,speed)))/10f);
 }
 public IBinder onBind(Intent i){return null;}
 public int onStartCommand(Intent i,int flags,int id){
  if(i==null||"end".equals(i.getAction())){finish("");return START_NOT_STICKY;}
  if(active!=null)return START_NOT_STICKY;
  try{
   NotificationManager nm=getSystemService(NotificationManager.class);
   nm.createNotificationChannel(new NotificationChannel("voice","语音通话",NotificationManager.IMPORTANCE_LOW));
   PendingIntent open=PendingIntent.getActivity(this,20,new Intent(this,Main.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),PendingIntent.FLAG_IMMUTABLE);
   PendingIntent end=PendingIntent.getService(this,21,new Intent(this,Call.class).setAction("end"),PendingIntent.FLAG_IMMUTABLE);
   note=new Notification.Builder(this,"voice").setSmallIcon(android.R.drawable.ic_btn_speak_now)
     .setContentTitle("林泽 · 语音通话").setContentText("点此返回通话").setOngoing(true).setContentIntent(open)
     .addAction(new Notification.Action.Builder(null,"挂断",end).build()).build();
   startForeground(21,note);
   active=this;lastError="";start=SystemClock.elapsedRealtime();
   SharedPreferences p=getSharedPreferences("device",0);
   host=p.getString("host","");
   Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
   cipher.init(Cipher.DECRYPT_MODE,Main.key(),new GCMParameterSpec(128,Base64.decode(p.getString("iv",""),2)));
   cipher.updateAAD(host.getBytes("UTF-8"));
   key=new String(cipher.doFinal(Base64.decode(p.getString("token",""),2)),"UTF-8");
   chat=i.hasExtra("chat")?i.getStringExtra("chat"):"";
   allowOverlap=i.getBooleanExtra("overlap",false);
   audio=getSystemService(AudioManager.class);
   IntentFilter noisy=new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
   if(Build.VERSION.SDK_INT>=33)registerReceiver(unplug,noisy,Context.RECEIVER_NOT_EXPORTED);
   else registerReceiver(unplug,noisy);
   registered=true;
   audio.registerAudioDeviceCallback(devices,ui);
   watchingDevices=true;
   AudioAttributes attrs=new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
   focus=new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT).setAudioAttributes(attrs)
    .setWillPauseWhenDucked(true).setOnAudioFocusChangeListener(v->{if(v==AudioManager.AUDIOFOCUS_LOSS)finish("其他应用接管了音频");else if(v<0&&!paused)pause();},ui).build();
   if(!SpeechRecognizer.isRecognitionAvailable(this)){finish("缺少系统语音识别服务");return START_NOT_STICKY;}
   tts=new TextToSpeech(this,status->ui.post(()->{
    if(closed)return;
    if(status!=0||tts.setLanguage(Locale.CHINESE)<0){finish("请安装中文语音包");return;}
    settings(tts,p.getString("speaker",""),p.getInt("speed",3));
    tts.setAudioAttributes(attrs);ready=true;listen();
   }));
   tts.setOnUtteranceProgressListener(new UtteranceProgressListener(){
    public void onStart(String id){}
    public void onDone(String id){ui.post(()->done(id));}
    public void onError(String id){ui.post(()->{if(id.equals(speaking))finish("朗读失败，请检查语音引擎");});}
   });
   ui.postDelayed(()->{if(!ready)finish("语音引擎启动超时");},15000);
   ui.postDelayed(()->finish("单次通话已满一小时"),3600000);
  }catch(Exception e){finish("无法启动通话，请检查麦克风权限和设备配对");}
  return START_NOT_STICKY;
 }
 void done(String id){
  if(!id.equals(speaking)||closed)return;
  clear();later(400);
 }
 void clear(){
  round++;speaking="";
  if(mic!=null){SpeechRecognizer old=mic;mic=null;old.cancel();old.destroy();}
  if(tts!=null)tts.stop();
  if(audio!=null&&focus!=null)audio.abandonAudioFocusRequest(focus);
 }
 void finish(String reason){
  if(closed)return;
  closed=true;ended=true;lastError=reason;clear();stopSelf();
 }
 public void onDestroy(){
  closed=true;ended=true;clear();ui.removeCallbacksAndMessages(null);
  if(registered)unregisterReceiver(unplug);
  if(watchingDevices)audio.unregisterAudioDeviceCallback(devices);
  if(tts!=null)tts.shutdown();
  if(audio!=null&&focus!=null)audio.abandonAudioFocusRequest(focus);
  net.shutdownNow();if(active==this)active=null;
  stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
 }
 void pause(){
  if(closed||!ready)return;
  if(!paused){clear();paused=true;state="已暂停";caption="麦克风已关闭，已提交的任务会继续";dialogue.proposed="";}
  else{paused=false;misses=0;caption="";listen();}
 }
 void interrupt(){
  if(!ready||closed||paused)return;
  dialogue.proposed="";clear();caption="";later(150);
 }
 void later(long delay){
  int r=round;ui.postDelayed(()->{if(r==round)listen();},delay);
 }
 boolean takeFocus(){
  int mode=audio.getMode();
  boolean granted=mode==AudioManager.MODE_NORMAL&&audio.requestAudioFocus(focus)==AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
  if(Conversation.canUseAudio(mode,granted))return true;
  pause();caption="音频正在使用中，请在通话结束后手动继续";return false;
 }
 void listen(){
  if(closed||paused||!ready)return;
  clear();if(!takeFocus())return;state="我在听";
  recognize(false);
 }
 void recognize(boolean overlap){
  final int r=round;
  try{
   mic=SpeechRecognizer.createSpeechRecognizer(this);
   mic.setRecognitionListener(new RecognitionListener(){
    boolean valid(){return r==round&&!closed&&!paused;}
    public void onReadyForSpeech(Bundle b){}
    public void onBeginningOfSpeech(){
     if(valid()&&!speaking.isEmpty()){speaking="";tts.stop();state="我在听";}
    }
    public void onRmsChanged(float f){}
    public void onBufferReceived(byte[] b){}
    public void onEndOfSpeech(){}
    public void onEvent(int t,Bundle b){}
    public void onPartialResults(Bundle b){
     if(valid()&&speaking.isEmpty()){
      ArrayList<String> words=b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
      if(words!=null&&!words.isEmpty())caption=words.get(0);
     }
    }
    public void onError(int code){
     if(!valid()||!speaking.isEmpty())return;
     if(code==SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS){finish("请授予麦克风权限");return;}
     if(++misses>=5){pause();caption="多次没有听清，请检查系统识别服务后继续";return;}
     clear();state="等待语音";later(Math.min(5000,misses*650));
    }
    public void onResults(Bundle b){
     if(!valid()||!speaking.isEmpty())return;
     ArrayList<String> words=b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
     if(words==null||words.isEmpty()||words.get(0).trim().isEmpty()){onError(7);return;}
     String text=words.get(0);clear();misses=0;
     if(Conversation.end(text)){finish("");return;}
     caption=text;
     String message=dialogue.interpret(text,SystemClock.elapsedRealtime());
     if(message.startsWith("提示 ")){speak(message.substring(3));return;}
     state="正在思考";int seq=round;
     net.submit(()->deliver(new Conversation.Delivery(message),seq));
    }
   });
   mic.startListening(new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
    .putExtra(RecognizerIntent.EXTRA_LANGUAGE,"zh-CN").putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS,true)
    .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE,true));
   ui.postDelayed(()->{if(r==round&&!closed&&speaking.isEmpty()){pause();caption="识别超时，请点继续";}},45000);
  }catch(Exception ex){if(!overlap)finish("无法打开语音识别");}
 }
 boolean headphones(){
  for(AudioDeviceInfo d:audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)){
   int t=d.getType();
   if(Conversation.headset(t))return true;
  }
  return false;
 }
 void speak(String text){
  if(closed||paused)return;
  clear();caption=text;state="林泽在说";
  boolean overlap=allowOverlap&&headphones()&&dialogue.proposed.isEmpty();
  if(!takeFocus())return;
  speaking=UUID.randomUUID().toString();
  String shortText=text.length()>550?text.substring(0,540)+"。完整内容在聊天里。":text;
  if(tts.speak(shortText,TextToSpeech.QUEUE_FLUSH,null,speaking)<0){finish("朗读失败");return;}
  final String expected=speaking;
  ui.postDelayed(()->{if(!closed&&expected.equals(speaking)){pause();caption="朗读超时，请点继续";}},180000);
  if(overlap)recognize(true);
 }
 JSONObject post(String path,JSONObject payload)throws Exception{
  if(ended)throw new InterruptedException();
  HttpsURLConnection c=(HttpsURLConnection)new URL(host+path).openConnection();current=c;
  try{
   c.setInstanceFollowRedirects(false);c.setConnectTimeout(7000);c.setReadTimeout(12000);
   c.setDoOutput(true);c.setRequestMethod("POST");c.setRequestProperty("Authorization","Bearer "+key);
   c.setRequestProperty("Content-Type","application/json");
   try(OutputStream out=c.getOutputStream()){out.write(payload.toString().getBytes("UTF-8"));}
   int code=c.getResponseCode();if(code==401||code==403)throw new SecurityException();
   if(code==409)throw new Outbox.Pending();
   if(code!=200)throw new IOException();
   ByteArrayOutputStream buf=new ByteArrayOutputStream();
   try(InputStream in=c.getInputStream()){
    byte[] b=new byte[8192];int n;while((n=in.read(b))!=-1){if(buf.size()+n>5000000)throw new IOException();buf.write(b,0,n);}
   }
   return new JSONObject(buf.toString("UTF-8"));
  }finally{current=null;c.disconnect();}
 }
 void deliver(Conversation.Delivery d,int seq){
  Outbox box;
  try{
   if(ended||seq!=round)return;
   box=new Outbox(getNoBackupFilesDir(),host,key,Main.key());
   box.stage(d.event,d.text,"",chat);
  }catch(Exception e){answer(seq,"未发送。请结束通话，在设置里检查未确认发送和本机存储。");return;}
  String job=null;int errors=0;
  for(int attempt=0;attempt<65&&!ended&&round==seq;attempt++){
   try{
    if(job==null){
     if(seq!=round||ended)return;
     job=post("/send",new JSONObject().put("event",d.event).put("chat",chat).put("text",d.text)).getString("job");
     if(job.isEmpty()){job=null;throw new IOException();}
     box.clear(d.event);
    }
    if(d.background()){
      JSONObject result=post("/history",new JSONObject().put("voiceJob",job));
      JSONArray records=result.getJSONArray("messages");
      for(int k=0;k<records.length();k++){
       JSONObject m=records.getJSONObject(k);
       if(job.equals(m.optString("id"))){
        boolean accepted=m.optString("text",d.text).startsWith("任务 ")&&m.optString("status").matches("queued|working|completed");
        answer(seq,accepted?"团队任务已登记，结果会留在聊天里。我们继续。":"未确认派单成功，请查看聊天。");return;
       }
      }
      answer(seq,"没有收到任务回执，请查看聊天记录。");return;
     }
    JSONObject history=post("/history",new JSONObject().put("voiceJob",job));
    JSONArray rows=history.getJSONArray("messages");
    for(int j=0;j<rows.length();j++){
     JSONObject m=rows.getJSONObject(j);
     if(job.equals(m.optString("id"))&&!m.optString("status").matches("queued|working")){
      String a=Feedback.reply(m.optString("status"),m.optString("answer"));
      if(d.text.equals("团队进度")){
       a=a.replaceAll("(?m)^[a-f0-9]{8} · ","").replace("working · ","正在处理，").replace("queued · ","排队中，")
         .replace("completed · ","已完成，").replace("cancelled · ","已取消，").replace("paused · ","已暂停，")
         .replace("failed · ","未完成，").replace("interrupted · ","已中断，");
      }
      answer(seq,a.isEmpty()?"任务状态已更新，请查看聊天。":a);return;
     }
    }
    errors=0;
   }catch(Outbox.Pending e){answer(seq,"请求编号冲突，请核对聊天历史。");return;}
   catch(SecurityException e){ui.post(()->{if(seq==round)finish("授权失败，请检查配对和服务端转发");});return;}
   catch(Exception e){
    if(++errors>=4){answer(seq,"连接中断，结果尚未确认。请先查看聊天记录，避免重复派单。");return;}
    ui.post(()->{if(seq==round)state="正在重连";});
   }
   try{Thread.sleep(errors==0?1100:1000L<<errors);}catch(InterruptedException e){return;}
  }
  answer(seq,"处理时间较长，请稍后在聊天里查看结果。");
 }
 void answer(int seq,String text){ui.post(()->{if(seq==round)speak(text);});}
}
