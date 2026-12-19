package cn.linze.pilot;
import android.app.Activity;
import android.content.SharedPreferences;
import android.os.*;
import android.widget.*;
import android.view.*;
import android.security.keystore.*;
import android.util.Base64;
import java.security.KeyStore;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;
import java.io.*;
import java.net.URL;
import java.util.UUID;
import org.json.*;

public class Main extends Activity {
 LinearLayout page,feed;
 TextView status;
 EditText entry;
 ScrollView scroll;
 SharedPreferences prefs;
 String host,token,last="",draft="",event="";
 boolean busy,visible,running;
 int generation;
 final Handler timer=new Handler(Looper.getMainLooper());
 final Runnable poll=new Runnable(){public void run(){
  if(visible && token!=null && !busy && (panel==null||!panel.isShowing()))request("/history",new JSONObject());
  if(visible)timer.postDelayed(this,running?1200:5000);
 }};
 int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
 TextView label(LinearLayout p,String value,int size){
  TextView v=new TextView(this);v.setText(value);v.setTextSize(size);v.setTextColor(0xff193c37);
  v.setPadding(dp(10),dp(9),dp(10),dp(9));p.addView(v);return v;
 }
 EditText input(String hint){
  EditText e=new EditText(this);e.setHint(hint);e.setMaxLines(4);page.addView(e);return e;
 }
 void button(String text,View.OnClickListener fn){
  Button b=new Button(this);b.setText(text);b.setOnClickListener(fn);page.addView(b);
 }
 static SecretKey key() throws Exception{
  KeyStore k=KeyStore.getInstance("AndroidKeyStore");k.load(null);
  if(!k.containsAlias("phone")){
   KeyGenerator g=KeyGenerator.getInstance("AES","AndroidKeyStore");
   g.init(new KeyGenParameterSpec.Builder("phone",3).setBlockModes("GCM").setEncryptionPaddings("NoPadding").build());
   return g.generateKey();
  }
  return (SecretKey)k.getKey("phone",null);
 }
 void save(String t)throws Exception{
  Cipher c=Cipher.getInstance("AES/GCM/NoPadding");c.init(Cipher.ENCRYPT_MODE,key());
  c.updateAAD(host.getBytes("UTF-8"));
  if(!prefs.edit().putString("host",host).putString("iv",Base64.encodeToString(c.getIV(),2))
   .putString("token",Base64.encodeToString(c.doFinal(t.getBytes("UTF-8")),2)).commit())throw new IOException();
  token=t;
 }
 android.speech.tts.TextToSpeech voice;
 boolean ready;
 String latest="",turn="",utter="";
 boolean live,recognizing,posting;
 Button talk;
 void stopTalk(){
  live=false;recognizing=false;posting=false;turn="";utter="";
  if(voice!=null)voice.stop();
  if(talk!=null)talk.setText("连续对话");
 }
 void listen(){
  if(!visible||!live||token==null)return;
  recognizing=true;
  try{
   startActivityForResult(new android.content.Intent(android.speech.RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
    .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE_MODEL,"free_form")
    .putExtra(android.speech.RecognizerIntent.EXTRA_PREFER_OFFLINE,true)
    .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE,"zh-CN"),42);
  }catch(Exception e){stopTalk();status.setText("未找到系统语音输入");}
 }
 void postSpeech(String value){
  if(!live||token==null)return;
  if(busy){timer.postDelayed(()->postSpeech(value),300);return;}
  posting=true;
  sendText("语音聊天 "+value);
 }
 protected void onActivityResult(int request,int result,android.content.Intent data){
  super.onActivityResult(request,result,data);
  if(request==42){
   recognizing=false;
   if(!live)return;
   java.util.ArrayList<String> values=data==null?null:data.getStringArrayListExtra(android.speech.RecognizerIntent.EXTRA_RESULTS);
   if(result!=RESULT_OK||values==null||values.isEmpty()){stopTalk();return;}
   String phrase=values.get(0).trim();
   if(phrase.isEmpty()||phrase.matches("(停止|结束对话|退出)[。！]?")){stopTalk();return;}
   postSpeech(phrase);
   return;
  }
  if(request==41 && result==RESULT_OK && data!=null && token!=null){
   java.util.ArrayList<String> words=data.getStringArrayListExtra(android.speech.RecognizerIntent.EXTRA_RESULTS);
   if(words!=null&&!words.isEmpty())entry.append(words.get(0));
  }
 }
 protected void onDestroy(){
  if(voice!=null)voice.shutdown();
  super.onDestroy();
 }
 public void onCreate(Bundle b){
  super.onCreate(b);
  voice=new android.speech.tts.TextToSpeech(this,s->{
   if(s==0&&voice!=null)ready=voice.setLanguage(java.util.Locale.CHINESE)>=0;
  });
  prefs=getSharedPreferences("device",0);host=prefs.getString("host","");
  try{if(!host.isEmpty()){
   Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
   c.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),2)));
   c.updateAAD(host.getBytes("UTF-8"));
   token=new String(c.doFinal(Base64.decode(prefs.getString("token",""),2)),"UTF-8");
  }}catch(Exception ex){prefs.edit().clear().apply();}
  voice.setOnUtteranceProgressListener(new android.speech.tts.UtteranceProgressListener(){
   public void onStart(String id){}
   public void onError(String id){runOnUiThread(()->{if(utter.equals(id))stopTalk();});}
   public void onDone(String id){runOnUiThread(()->{if(live&&utter.equals(id)){utter="";listen();}});}
  });
  page=new LinearLayout(this);page.setOrientation(1);page.setBackgroundColor(0xfff6f6ef);
  page.setOnApplyWindowInsetsListener((v,i)->{
   v.setPadding(dp(18),i.getSystemWindowInsetTop()+dp(8),dp(18),i.getSystemWindowInsetBottom()+dp(8));return i;});
  setContentView(page);screen();
 }
 protected void onResume(){super.onResume();visible=true;timer.post(poll);}
 protected void onPause(){if(panel!=null)panel.dismiss();if(!recognizing)stopTalk();visible=false;timer.removeCallbacks(poll);super.onPause();}
 void screen(){
  page.removeAllViews();last="";
  label(page,"林泽    /    LINZE",23);
  status=label(page,token==null?"连接你的私人服务器":"正在同步",14);
  if(token==null){
   EditText url=input("https://你的专用域名");url.setSingleLine();url.setText(host);
   EditText code=input("24 位一次性配对码");code.setSingleLine();code.setInputType(129);
   button("配对设备",v->{
    if(busy)return;
    try{
     URL u=new URL(url.getText().toString().trim());
     if(!u.getProtocol().equals("https")||u.getHost().isEmpty()||u.getUserInfo()!=null||
        u.getQuery()!=null||u.getRef()!=null||!u.getPath().matches("/?"))throw new IOException();
     host="https://"+u.getAuthority();
     String val=code.getText().toString().trim();
     if(!val.matches("[a-f0-9]{24}"))throw new IOException();
     request("/pair",new JSONObject().put("code",val).put("label",Build.MODEL));
    }catch(Exception ex){status.setText("请检查 HTTPS 域名和配对码");}
   });
   label(page,"在电脑端打开「通讯」，生成 5 分钟有效的配对码。仅连接你信任的服务器。",15);
  }else{
   scroll=new ScrollView(this);feed=new LinearLayout(this);feed.setOrientation(1);scroll.addView(feed);
   page.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
   entry=input("和林泽说点什么…");
   button("发送",v->{
    if(busy){status.setText("同步中，请稍后再发");return;}
    String text=entry.getText().toString().trim();if(text.isEmpty())return;
    if(!text.equals(draft)){draft=text;event=UUID.randomUUID().toString();}
    try{request("/send",new JSONObject().put("text",text).put("event",event));}catch(Exception ignored){}
   });
   LinearLayout bar=new LinearLayout(this);HorizontalScrollView rail=new HorizontalScrollView(this);rail.addView(bar);page.addView(rail);
   action(bar,"用量",v->sendText("用量报告"));
   action(bar,"进度",v->sendText("团队进度"));
   action(bar,"复盘",v->sendText("主动复盘"));
   action(bar,"工作现场",v->remote("view","",0,0));
   action(bar,"即时提醒",v->{
    IntentLive();
   });
   action(bar,"截图",v->{if(!busy)request("/frame",new JSONObject());});
   action(bar,"停止",v->control("","stop","停止所有私人分区排队和运行中的任务？已发出的请求可能继续计费。"));
   LinearLayout audio=new LinearLayout(this);HorizontalScrollView strip=new HorizontalScrollView(this);strip.addView(audio);page.addView(strip);
   action(audio,"语音输入",v->{
    try{startActivityForResult(new android.content.Intent(android.speech.RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
     .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE_MODEL,"free_form")
     .putExtra(android.speech.RecognizerIntent.EXTRA_PREFER_OFFLINE,true)
     .putExtra(android.speech.RecognizerIntent.EXTRA_LANGUAGE,"zh-CN"),41);}
    catch(Exception e){status.setText("未找到系统语音输入");}
   });
   action(audio,"朗读",v->{
    if(ready&&!latest.isEmpty())voice.speak(latest.substring(0,Math.min(latest.length(),3900)),0,null,"reply");
    else status.setText("暂无回复或缺少中文语音引擎");
   });
   action(audio,"打断",v->{if(live&&!utter.isEmpty()){utter="";voice.stop();listen();}else voice.stop();});
   action(audio,"静音",v->stopTalk());
   talk=new Button(this);talk.setText("连续对话");page.addView(talk);
   talk.setOnClickListener(v->{
    if(live){stopTalk();return;}
    if(!ready){status.setText("请先配置中文语音引擎");return;}
    new android.app.AlertDialog.Builder(this).setMessage("识别结果会自动作为聊天发送，系统识别与朗读可能联网。说停止或点结束即可退出。")
     .setNegativeButton("取消",null).setPositiveButton("开始",(d,w)->{
      live=true;talk.setText("结束对话");listen();
     }).show();
   });
   action(audio,"提醒",v->{
    if(getSystemService(android.app.job.JobScheduler.class).getPendingJob(11)!=null){
     getSystemService(android.app.job.JobScheduler.class).cancel(11);
     status.setText("后台检查已关闭");return;
    }
    if(Build.VERSION.SDK_INT>=33)requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},3);
    getSystemService(android.app.job.JobScheduler.class).schedule(new android.app.job.JobInfo.Builder(11,
      new android.content.ComponentName(this,Updates.class)).setRequiredNetworkType(1).setPeriodic(900000L).build());
    status.setText("已安排定期检查，提醒取决于系统权限和省电策略");
   });
   button("断开本机连接",v->{getSystemService(android.app.job.JobScheduler.class).cancel(11);stopService(new android.content.Intent(this,Live.class));stopTalk();latest="";generation++;busy=false;token=null;draft="";prefs.edit().clear().apply();screen();});
  }
 }
 void IntentLive(){
  android.content.Intent i=new android.content.Intent(this,Live.class);
  if(Live.enabled){stopService(i);status.setText("即时提醒已停用");return;}
  if(Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=0){
   requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},4);status.setText("授权后再次点击即时提醒");return;
  }
  getSystemService(android.app.job.JobScheduler.class).cancel(11);
  startForegroundService(i);
 }
 void action(LinearLayout parent,String name,View.OnClickListener fn){
  Button b=new Button(this);b.setText(name);b.setOnClickListener(fn);parent.addView(b);
 }
 void sendText(String text){
  if(busy)return;
  try{request("/send",new JSONObject().put("text",text).put("event",UUID.randomUUID().toString()));}catch(Exception ignored){}
 }
 void control(String id,String op,String message){
  new android.app.AlertDialog.Builder(this).setMessage(message).setNegativeButton("返回",null)
   .setPositiveButton("确定",(d,w)->{
    if(!busy)try{request("/control",new JSONObject().put("job",id).put("action",op));}catch(Exception ignored){}
   }).show();
 }
 android.app.AlertDialog panel;
 ImageView monitor;
 TextView caption;
 String nonce="";
 void remote(String act,String input,double x,double y){
  if(busy)return;
  try{
   JSONObject obj=new JSONObject().put("action",act).put("nonce",nonce);
   if(act.equals("click"))obj.put("x",x).put("y",y);
   if(act.equals("text"))obj.put("text",input);
   if(act.equals("key"))obj.put("key",input);
   request("/workspace",obj);
  }catch(Exception ignored){}
 }
 void picture(JSONObject res)throws Exception{
  if(res.optBoolean("ended")){if(panel!=null)panel.dismiss();return;}
  if(!visible)return;
  if(panel==null||!panel.isShowing()){
   LinearLayout box=new LinearLayout(this);box.setOrientation(1);
   caption=label(box,"工作现场",14);
   monitor=new ImageView(this);monitor.setScaleType(ImageView.ScaleType.FIT_CENTER);
   box.addView(monitor,new LinearLayout.LayoutParams(-1,0,1));
   monitor.setOnTouchListener((v,e)->{
    if(e.getAction()==MotionEvent.ACTION_UP&&monitor.getDrawable()!=null){
     android.graphics.Matrix inverse=new android.graphics.Matrix();
     float[] xy={e.getX(),e.getY()};
     if(monitor.getImageMatrix().invert(inverse)){
      inverse.mapPoints(xy);
      double x=xy[0]/monitor.getDrawable().getIntrinsicWidth(),y=xy[1]/monitor.getDrawable().getIntrinsicHeight();
      if(x>=0&&x<1&&y>=0&&y<1)remote("click","",x,y);
     }
    }
    return true;
   });
   EditText input=new EditText(this);input.setHint("输入到当前焦点");input.setSingleLine();box.addView(input);
   HorizontalScrollView strip=new HorizontalScrollView(this);LinearLayout actions=new LinearLayout(this);
   strip.addView(actions);box.addView(strip);
   action(actions,"刷新",v->remote("view","",0,0));
   action(actions,"输入",v->remote("text",input.getText().toString(),0,0));
   for(String key:new String[]{"Enter","Tab","Backspace","Escape","PageUp","PageDown"})
     action(actions,key,v->remote("key",key,0,0));
   action(actions,"结束授权",v->remote("end","",0,0));
   panel=new android.app.AlertDialog.Builder(this).setView(box).setNegativeButton("关闭画面",null).create();
   panel.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
   panel.setOnDismissListener(d->{monitor.setImageDrawable(null);nonce="";});
   panel.show();panel.getWindow().setLayout(-1,-1);
  }
  byte[] bytes=Base64.decode(res.getString("image"),2);
  nonce=res.getString("nonce");
  final String shown=nonce;
  timer.postDelayed(()->{if(shown.equals(nonce)&&panel!=null)panel.dismiss();},1000L*res.getInt("seconds"));
  monitor.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(bytes,0,bytes.length));
  caption.setText(res.getString("target")+" · 剩余 "+res.getInt("seconds")+" 秒 · 点图操作");
 }
 void request(String path,JSONObject body){
  busy=true;int g=generation;String address=host+path,auth=token;
  new Thread(()->{
   HttpsURLConnection c=null;
   try{
    c=(HttpsURLConnection)new URL(address).openConnection();c.setInstanceFollowRedirects(false);
    c.setConnectTimeout(8000);c.setReadTimeout(15000);c.setDoOutput(true);c.setRequestMethod("POST");
    c.setRequestProperty("Content-Type","application/json");
    if(auth!=null)c.setRequestProperty("Authorization","Bearer "+auth);
    try(OutputStream out=c.getOutputStream()){out.write(body.toString().getBytes("UTF-8"));}
    if(c.getResponseCode()==401)throw new SecurityException();
    if(c.getResponseCode()!=200)throw new IOException();
    ByteArrayOutputStream buf=new ByteArrayOutputStream();
    try(InputStream in=c.getInputStream()){byte[] b=new byte[8192];int n;
     while((n=in.read(b))!=-1){buf.write(b,0,n);if(buf.size()>5000000)throw new IOException();}}
    JSONObject res=new JSONObject(buf.toString("UTF-8"));
    runOnUiThread(()->{
     if(g!=generation||isDestroyed())return;busy=false;
     try{
      if(path.equals("/pair")){save(res.getString("token"));screen();request("/history",new JSONObject());}
      else if(path.equals("/workspace"))picture(res);
      else if(path.equals("/frame")){
       byte[] raw=Base64.decode(res.getString("image"),2);
       if(raw.length==0){status.setText("电脑端尚未分享截图或已失效");return;}
       ImageView image=new ImageView(this);
       image.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(raw,0,raw.length));
       android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this).setView(image).setPositiveButton("关闭",null).create();
       dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);dialog.show();
      }
      else if(path.equals("/control"))request("/history",new JSONObject());
      else if(path.equals("/send")){
       if(posting){posting=false;turn=res.getString("job");}
       else if(entry.getText().toString().trim().equals(draft))entry.setText("");
       draft="";request("/history",new JSONObject());
      }else{
       JSONArray msgs=res.getJSONArray("messages");status.setText("已连接 · 最近 30 条私人对话");
       if(last.equals(res.toString()))return;last=res.toString();feed.removeAllViews();running=false;latest="";
       if(msgs.length()==0)label(feed,"你好，我是林泽。",18);
       for(int i=0;i<msgs.length();i++){
        JSONObject m=msgs.getJSONObject(i);label(feed,"我   "+m.getString("text"),16).setBackgroundColor(0xffdcebe2);
        String a=m.getString("answer");if(!a.isEmpty()&&!m.getString("status").equals("working"))latest=a;label(feed,"林泽   "+(a.isEmpty()?m.getString("status"):a),16).setTextIsSelectable(true);
        String id=m.optString("id"),state=m.optString("status");
        if(live&&turn.equals(id)&&!a.isEmpty()&&!state.equals("working")&&!state.equals("queued")){
         turn="";utter=UUID.randomUUID().toString();
         if(voice.speak(a.substring(0,Math.min(a.length(),3900)),0,null,utter)<0)stopTalk();
        }
        if(state.equals("working")||state.equals("queued")||state.equals("waiting_node")||state.equals("dispatched"))running=true;
        if(res.optBoolean("resume")&&m.optString("text").startsWith("任务 ")&&state.matches("paused|failed|interrupted"))
         action(feed,"从检查点继续",v->control(id,"resume","复用已保存步骤，未记录的调用可能重新计费。确认继续？"));
        if(res.optBoolean("controls") && (state.equals("queued")||state.equals("working")||state.equals("held"))){
         label(feed,m.optString("progress"),13);
         LinearLayout row=new LinearLayout(this);feed.addView(row);
         if(state.equals("queued"))action(row,"暂缓",v->control(id,"hold","暂缓这条排队任务？"));
         if(state.equals("held"))action(row,"继续",v->control(id,"release","恢复排队？"));
         if(state.equals("working")&&m.optString("text").startsWith("任务 "))action(row,"暂停",v->control(id,"pause","在调用边界暂停？可在网页端继续。"));
         action(row,"取消",v->control(id,"cancel","取消这个任务？已发出的请求无法撤回。"));
        }
       }
       JSONArray pending=res.optJSONArray("pending");
       if(pending!=null)for(int j=0;j<pending.length();j++){
        JSONObject item=pending.getJSONObject(j);String id=item.getString("id");
        label(feed,"建议记住 · "+item.getString("name")+" = "+item.getString("value"),15);
        LinearLayout row=new LinearLayout(this);feed.addView(row);
        action(row,"确认",v->sendText("确认记忆 "+id));
        action(row,"忽略",v->sendText("忽略记忆 "+id));
       }
       scroll.post(()->scroll.fullScroll(View.FOCUS_DOWN));
      }
     }catch(Exception ex){status.setText("响应或设备存储异常");}
    });
   }catch(Exception ex){runOnUiThread(()->{
    if(g!=generation||isDestroyed())return;busy=false;
    if(path.equals("/workspace")&&!(ex instanceof SecurityException)){
     if(panel!=null)panel.dismiss();
     status.setText("请在电脑端通讯页授权，或检查 /workspace 转发。若操作结果不明，请刷新确认。");return;
    }
    stopTalk();if(ex instanceof SecurityException){token=null;prefs.edit().clear().apply();screen();status.setText("授权失效，请重新配对");}
    else status.setText("连接失败，请检查网络、证书或地址");
   });}finally{if(c!=null)c.disconnect();}
  }).start();
 }
}
