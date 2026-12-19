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
  TextView v=new TextView(this);v.setText(value);v.setTextSize(size);v.setTextColor(INK);
  v.setPadding(dp(10),dp(9),dp(10),dp(9));p.addView(v);return v;
 }
 EditText input(String hint){
  EditText e=new EditText(this);e.setHint(hint);e.setBackground(shape(SOFT,19));e.setPadding(dp(14),dp(14),dp(14),dp(14));e.setTextColor(INK);e.setTextSize(16);e.setMaxLines(4);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.bottomMargin=dp(12);page.addView(e,lp);return e;
 }
 void button(String text,View.OnClickListener fn){
  Button b=new Button(this);style(b,IRIS,-1);b.setText(text);b.setOnClickListener(fn);page.addView(b);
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
  page=new LinearLayout(this);page.setOrientation(1);page.setBackgroundColor(0xfffafaff);
  page.setOnApplyWindowInsetsListener((v,i)->{
   int edge=Math.max(dp(14),(v.getWidth()-dp(720))/2);v.setPadding(edge,i.getSystemWindowInsetTop()+dp(8),edge,i.getSystemWindowInsetBottom()+dp(8));return i;});
  getWindow().getDecorView().setSystemUiVisibility(8208);
  setContentView(page);screen();
 }
 protected void onResume(){super.onResume();visible=true;timer.post(poll);}
 protected void onPause(){if(panel!=null)panel.dismiss();if(!recognizing)stopTalk();visible=false;timer.removeCallbacks(poll);super.onPause();}
 static final int INK=0xff202039,IRIS=0xff6150df,SOFT=0xfff1efff;
 android.graphics.drawable.GradientDrawable shape(int color,int radius){
  android.graphics.drawable.GradientDrawable d=new android.graphics.drawable.GradientDrawable();
  d.setColor(color);d.setCornerRadius(dp(radius));return d;
 }
 void style(Button b,int bg,int fg){
  b.setAllCaps(false);b.setStateListAnimator(null);b.setTextSize(15);b.setTextColor(fg);
  b.setBackground(new android.graphics.drawable.RippleDrawable(android.content.res.ColorStateList.valueOf(0x207e72cc),shape(bg,24),null));
  b.setMinWidth(0);b.setMinimumWidth(0);b.setPadding(dp(12),0,dp(12),0);
 }
 Button pill(LinearLayout row,String title,View.OnClickListener fn){
  Button b=new Button(this);style(b,SOFT,IRIS);b.setText(title);b.setOnClickListener(fn);
  LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-2,dp(46));lp.setMargins(dp(3),dp(4),dp(3),dp(4));row.addView(b,lp);return b;
 }
 class Mark extends View {
  Mark(){super(Main.this);}
  protected void onDraw(android.graphics.Canvas c){
   float u=getWidth()/100f;c.scale(u,u);
   android.graphics.Paint p=new android.graphics.Paint(1);
   p.setShader(new android.graphics.LinearGradient(10,5,80,98,0xff9f91ff,0xff4936cc,android.graphics.Shader.TileMode.CLAMP));
   c.drawRoundRect(4,4,96,96,34,34,p);
   p.setShader(null);p.setColor(0xffffffff);p.setStrokeCap(android.graphics.Paint.Cap.ROUND);p.setStrokeWidth(7);
   int[] heights={6,16,24,13,6};
   for(int i=0;i<5;i++)c.drawLine(26+i*12,50-heights[i],26+i*12,50+heights[i],p);
  }
 }
 void welcome(){
  LinearLayout intro=new LinearLayout(this);intro.setOrientation(1);intro.setGravity(Gravity.CENTER);
  feed.addView(intro,-1,-2);intro.setPadding(0,dp(32),0,dp(26));
  intro.addView(new Mark(),dp(68),dp(68));
  TextView hello=label(intro,"你好，我是林泽",25);hello.setGravity(17);hello.setTypeface(null,1);
  TextView sub=label(intro,"今天想从哪件事开始？",15);sub.setGravity(17);sub.setTextColor(0xff686880);
  sub.setPadding(0,0,0,dp(22));
  pill(intro,"查看团队进度",v->sendText("团队进度"));
  pill(intro,"帮我复盘最近的想法",v->sendText("主动复盘"));
 }
 void message(String text,boolean mine){
  TextView v=new TextView(this);v.setText(text);v.setTextSize(16);v.setTextColor(INK);v.setLineSpacing(dp(4),1);
  v.setTextIsSelectable(true);v.setPadding(dp(15),dp(11),dp(15),dp(11));
  LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-2,-2);
  lp.gravity=mine?Gravity.END:Gravity.START;lp.setMargins(mine?dp(36):0,dp(8),mine?0:dp(12),dp(8));
  if(mine)v.setBackground(shape(0xffeae6ff,19));
  else{
   LinearLayout id=new LinearLayout(this);id.setGravity(16);feed.addView(id);id.addView(new Mark(),dp(26),dp(26));
   label(id,"林泽",14).setTypeface(null,1);v.setPadding(0,0,0,dp(10));
  }
  feed.addView(v,lp);
 }
 void sheet(String name,LinearLayout options){
  if(options.getParent()!=null)((ViewGroup)options.getParent()).removeView(options);
  android.app.Dialog d=new android.app.Dialog(this);d.requestWindowFeature(Window.FEATURE_NO_TITLE);
  ScrollView wrap=new ScrollView(this);wrap.addView(options);wrap.setPadding(dp(16),dp(12),dp(16),dp(26));
  wrap.setBackground(shape(0xffffffff,28));d.setContentView(wrap);d.setTitle(name);
  for(int i=0;i<options.getChildCount();i++){
   Button b=(Button)options.getChildAt(i);
   b.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);
   b.setTextColor(b.getText().toString().matches("停止所有任务|断开本机连接")?0xffb52b45:INK);
   b.setOnClickListener(v->{d.dismiss();((View.OnClickListener)v.getTag()).onClick(v);});
  }
  Window w=d.getWindow();w.setBackgroundDrawableResource(android.R.color.transparent);w.setGravity(Gravity.BOTTOM);
  d.show();w.setLayout(Math.min(getResources().getDisplayMetrics().widthPixels,dp(540)),-2);
 }
 void screen(){
  page.removeAllViews();last="";
  if(token==null){
   page.addView(new Mark(),dp(58),dp(58));
   label(page,"连接林泽",26).setTypeface(null,1);
   status=label(page,"输入你的服务器地址和配对码",14);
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
   LinearLayout bar=new LinearLayout(this),audio=new LinearLayout(this),top=new LinearLayout(this);
   bar.setOrientation(1);audio.setOrientation(1);top.setGravity(16);page.addView(top);
   top.addView(new Mark(),dp(38),dp(38));
   TextView name=label(top,"林泽",20);name.setTypeface(null,1);name.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
   talk=pill(top,"连续对话",null);
   Button menu=pill(top,"•••",v->sheet("工具",bar));menu.setContentDescription("工具和设备");
   status=label(page,"正在同步",13);status.addTextChangedListener(new android.text.TextWatcher(){public void beforeTextChanged(CharSequence s,int a,int b,int c){}public void afterTextChanged(android.text.Editable e){}public void onTextChanged(CharSequence s,int a,int b,int c){status.setVisibility(View.VISIBLE);}});status.setTextColor(0xff62637a);
   scroll=new ScrollView(this);feed=new LinearLayout(this);feed.setOrientation(1);scroll.addView(feed);
   scroll.setFillViewport(true);feed.setGravity(Gravity.CENTER_VERTICAL);
   page.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
   LinearLayout compose=new LinearLayout(this);compose.setGravity(16);compose.setBackground(shape(-1,28));
   compose.setElevation(dp(3));compose.setPadding(dp(3),dp(3),dp(3),dp(3));page.addView(compose);
   entry=new EditText(this);entry.setHint("和林泽聊聊…");entry.setTextSize(16);entry.setTextColor(INK);entry.setHintTextColor(0xff74748a);
   entry.setMaxLines(4);entry.setBackground(null);entry.setPadding(dp(8),dp(8),dp(6),dp(8));
   compose.addView(entry,new LinearLayout.LayoutParams(0,-2,1));
   Button mic=pill(compose,"语音",v->audio.getChildAt(0).performClick());
   mic.setOnLongClickListener(v->{sheet("语音设置",audio);return true;});
   Button send=pill(compose,"↑",v->{
    if(busy){status.setText("同步中，请稍后再发");return;}
    String text=entry.getText().toString().trim();if(text.isEmpty())return;
    if(!text.equals(draft)){draft=text;event=UUID.randomUUID().toString();}
    try{request("/send",new JSONObject().put("text",text).put("event",event));}catch(Exception ignored){}
   });
   style(send,IRIS,-1);send.setTextSize(22);send.setContentDescription("发送消息");send.setWidth(dp(46));
   action(bar,"语音与朗读",v->sheet("语音设置",audio));
   action(bar,"用量",v->sendText("用量报告"));
   action(bar,"进度",v->sendText("团队进度"));
   action(bar,"复盘",v->sendText("主动复盘"));
   action(bar,"工作现场",v->remote("view","",0,0));
   action(bar,"即时提醒",v->{
    IntentLive();
   });
   action(bar,"截图",v->{if(!busy)request("/frame",new JSONObject());});
   action(bar,"停止所有任务",v->control("","stop","停止所有私人分区排队和运行中的任务？已发出的请求可能继续计费。"));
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
   talk.setOnClickListener(v->{
    if(live){stopTalk();return;}
    if(!ready){status.setText("请先配置中文语音引擎");return;}
    new android.app.AlertDialog.Builder(this).setMessage("识别结果会自动作为聊天发送，系统识别与朗读可能联网。说停止或点结束即可退出。")
     .setNegativeButton("取消",null).setPositiveButton("开始",(d,w)->{
      live=true;talk.setText("结束对话");listen();
     }).show();
   });
   action(bar,"定期提醒",v->{
    if(getSystemService(android.app.job.JobScheduler.class).getPendingJob(11)!=null){
     getSystemService(android.app.job.JobScheduler.class).cancel(11);
     status.setText("后台检查已关闭");return;
    }
    if(Build.VERSION.SDK_INT>=33)requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},3);
    getSystemService(android.app.job.JobScheduler.class).schedule(new android.app.job.JobInfo.Builder(11,
      new android.content.ComponentName(this,Updates.class)).setRequiredNetworkType(1).setPeriodic(900000L).build());
    status.setText("已安排定期检查，提醒取决于系统权限和省电策略");
   });
   action(bar,"断开本机连接",v->new android.app.AlertDialog.Builder(this).setMessage("断开后需要重新配对，确定继续？").setNegativeButton("取消",null).setPositiveButton("断开",(dialog,index)->{getSystemService(android.app.job.JobScheduler.class).cancel(11);stopService(new android.content.Intent(this,Live.class));stopTalk();latest="";generation++;busy=false;token=null;draft="";prefs.edit().clear().apply();screen();}).show());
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
  Button b=pill(parent,name,fn);b.setTag(fn);if(parent.getOrientation()==1)b.getLayoutParams().width=-1;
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
       JSONArray msgs=res.getJSONArray("messages");status.setText("已连接");status.setVisibility(View.GONE);
       if(last.equals(res.toString()))return;last=res.toString();feed.removeAllViews();running=false;latest="";
       feed.setGravity(msgs.length()==0?16:48);if(msgs.length()==0)welcome();
       for(int i=0;i<msgs.length();i++){
        JSONObject m=msgs.getJSONObject(i);message(m.getString("text"),true);
        String a=m.getString("answer");if(!a.isEmpty()&&!m.getString("status").equals("working"))latest=a;message(a.isEmpty()?("queued".equals(m.optString("status"))?"等待处理…":"working".equals(m.optString("status"))?"正在思考…":m.optString("status")):a,false);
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
       if(msgs.length()>0)scroll.post(()->scroll.fullScroll(View.FOCUS_DOWN));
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
