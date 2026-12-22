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
  if(visible && !browsing && Call.active==null && token!=null && !loading && !busy && (panel==null||!panel.isShowing()))request("/history",new JSONObject());
  if(visible)timer.postDelayed(this,running?1200:5000);
 }};
 int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
 TextView label(LinearLayout p,String value,int size){
  TextView v=new TextView(this);v.setText(value);v.setTextSize(size);v.setTextColor(INK);
  v.setPadding(dp(10),dp(9),dp(10),dp(9));p.addView(v);return v;
 }
 EditText input(String hint){
  EditText e=new EditText(this);e.setHint(hint);e.setHintTextColor(MUTED);e.setBackground(shape(SOFT,19));e.setPadding(dp(14),dp(14),dp(14),dp(14));e.setTextColor(INK);e.setTextSize(16);e.setMaxLines(4);LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-1,-2);lp.bottomMargin=dp(12);page.addView(e,lp);return e;
 }
 void button(String text,View.OnClickListener fn){
  Button b=new Button(this);style(b,IRIS,BG);b.setText(text);b.setOnClickListener(fn);page.addView(b);
 }
 static synchronized SecretKey key() throws Exception{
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
 String latest="";
 Icon talk;
 void refreshVoice(){
  if(talk==null||entry==null)return;
  boolean typing=Call.active==null&&(files.length()>0||!entry.getText().toString().trim().isEmpty());
  talk.setVisibility(typing?View.GONE:View.VISIBLE);
  talk.setContentDescription(Call.active!=null?"返回通话":"语音通话");talk.invalidate();
  LinearLayout row=(LinearLayout)talk.getParent();
  row.getChildAt(row.getChildCount()-1).setVisibility(typing?View.VISIBLE:View.GONE);
 }
 android.app.Dialog callWindow;
 boolean overlap;
 void stopTalk(){
  Call service=Call.active;if(service!=null)service.finish("");
  if(voice!=null)voice.stop();
  if(callWindow!=null)callWindow.dismiss();
  refreshVoice();
 }
 void voiceOptions(){
  if(!ready){notice("请检查系统中文语音引擎");return;}
  LinearLayout content=new LinearLayout(this);content.setOrientation(1);content.setPadding(dp(18),0,dp(18),dp(8));
  java.util.List<String> names=new java.util.ArrayList<>(),labels=new java.util.ArrayList<>();
  names.add("");labels.add("系统中文默认音色");
  java.util.Set<android.speech.tts.Voice> choices=voice.getVoices();
  if(choices!=null)for(android.speech.tts.Voice v:choices){
   if(v!=null&&v.getLocale()!=null&&"zh".equals(v.getLocale().getLanguage())){
    names.add(v.getName());labels.add(v.getName()+(v.isNetworkConnectionRequired()?" · 联网":" · 本地"));
   }
  }
  Spinner list=new Spinner(this);list.setAdapter(new ArrayAdapter<String>(this,android.R.layout.simple_spinner_dropdown_item,labels));
  list.setSelection(Math.max(0,names.indexOf(prefs.getString("speaker",""))));content.addView(list);
  TextView rate=label(content,"语速",15);SeekBar speed=new SeekBar(this);speed.setMax(10);content.addView(speed);
  speed.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener(){
   public void onProgressChanged(SeekBar b,int n,boolean user){rate.setText("语速   "+((7+n)/10f)+" ×");}
   public void onStartTrackingTouch(SeekBar b){}
   public void onStopTrackingTouch(SeekBar b){}
  });
  speed.setProgress(prefs.getInt("speed",3));rate.setText("语速   "+((7+speed.getProgress())/10f)+" ×");
  pill(content,"试听",v->{
   Call.settings(voice,names.get(list.getSelectedItemPosition()),speed.getProgress());
   voice.speak("你好，我是林泽。今天想从哪件事开始？",0,null,"demo");
  });
  new android.app.AlertDialog.Builder(this).setTitle("通话音色和语速").setView(content)
    .setNegativeButton("取消",null).setPositiveButton("保存",(d,w)->prefs.edit()
      .putString("speaker",names.get(list.getSelectedItemPosition())).putInt("speed",speed.getProgress()).apply())
    .setOnDismissListener(d->{voice.stop();Call.settings(voice,prefs.getString("speaker",""),prefs.getInt("speed",3));}).show();
 }
 void startVoice(){
  if(Call.active!=null){showCall();return;}
  if(busy){notice("正在同步，请稍后重试");return;}
  if(loading||uploading||token==null){notice("请等待附件处理完成");return;}
  if(!online){notice("请等待服务器同步并确认已配置模型");return;}
  CheckBox box=new CheckBox(this);box.setText("耳机插话（实验性，可能误识别回声）");
  new android.app.AlertDialog.Builder(this).setTitle("和林泽通话").setView(box)
   .setMessage("通话时麦克风可在锁屏和切换应用后继续使用。识别的文字会发送给你的服务器，系统语音服务可能联网。说「挂断」或用通知结束。\n\n说「交给团队」加任务内容，听完复述再说「确认派单」。")
   .setNegativeButton("取消",null).setPositiveButton("开始通话",(d,w)->{
    overlap=box.isChecked();
    if(checkSelfPermission("android.permission.RECORD_AUDIO")!=0||
       (Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=0)){
     requestPermissions(Build.VERSION.SDK_INT>=33?new String[]{"android.permission.RECORD_AUDIO","android.permission.POST_NOTIFICATIONS"}:new String[]{"android.permission.RECORD_AUDIO"},72);
    }else launch();
   }).show();
 }
 public void onRequestPermissionsResult(int code,String[] permissions,int[] results){
  super.onRequestPermissionsResult(code,permissions,results);
  if(code==72){
   if(results.length==0){notice("未开始通话");return;}
   for(int r:results)if(r!=0){notice("通话需要录音和通知权限，方便锁屏后挂断");return;}
   launch();
  }
 }
 void launch(){
  if(token==null||isFinishing())return;
  try{
   voice.stop();Call.lastError="";
   startForegroundService(new android.content.Intent(this,Call.class).putExtra("chat",chat).putExtra("overlap",overlap));
   showCall();
  }catch(Exception e){notice("系统阻止启动语音服务，请在前台重试");}
 }
 void showCall(){
  if(isDestroyed()||isFinishing()||(callWindow!=null&&callWindow.isShowing()))return;
  android.app.Dialog d=new android.app.Dialog(this,android.R.style.Theme_Material_Light_NoActionBar_Fullscreen);
  callWindow=d;Window win=d.getWindow();win.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
  LinearLayout root=new LinearLayout(this);root.setOrientation(1);root.setGravity(17);root.setPadding(dp(16),dp(20),dp(16),dp(28));
  root.setBackgroundColor(BG);
  TextView time=label(root,"林泽",16);time.setGravity(17);
  LinearLayout center=new LinearLayout(this);center.setOrientation(1);center.setGravity(17);
  root.addView(center,new LinearLayout.LayoutParams(-1,0,1));
  center.setGravity(Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);center.setPadding(0,0,0,dp(22));
  TextView phase=label(center,"正在连接",22);phase.setGravity(17);phase.setTypeface(null,1);
  TextView sub=label(center,"",16);sub.setMaxLines(5);sub.setEllipsize(android.text.TextUtils.TruncateAt.END);sub.setGravity(17);
  TextView hint=label(root,"说「交给团队」安排任务 · 说「挂断」结束",13);hint.setTextColor(MUTED);hint.setGravity(17);
  LinearLayout controls=new LinearLayout(this);controls.setGravity(17);root.addView(controls);
  Button pause=pill(controls,"暂停",v->{Call c=Call.active;if(c!=null)c.pause();});
  Button cut=pill(controls,"打断",v->{Call c=Call.active;if(c!=null)c.interrupt();});
  Button end=pill(controls,"挂断",v->{stopService(new android.content.Intent(this,Call.class));stopTalk();});
  style(end,0xffcc3045,-1);
  FrameLayout backdrop=new FrameLayout(this);
  ImageView scene=new ImageView(this);scene.setImageResource(picture("call_scene"));
  scene.setScaleType(ImageView.ScaleType.CENTER_CROP);backdrop.addView(scene,-1,-1);
  root.setBackgroundColor(0x94000000);backdrop.addView(root,-1,-1);
  for(TextView line:new TextView[]{time,phase,sub,hint})line.setTextColor(-1);
  d.setContentView(backdrop);d.setOnCancelListener(v->stopTalk());d.show();
  long opened=SystemClock.elapsedRealtime();
  timer.post(new Runnable(){public void run(){
   if(!d.isShowing()||isDestroyed())return;
   if(!visible){timer.postDelayed(this,1000);return;}
   Call c=Call.active;long now=SystemClock.elapsedRealtime();
   if(c==null||c.closed){
    if(!Call.lastError.isEmpty()||now-opened>3500){
     d.dismiss();refreshVoice();if(!Call.lastError.isEmpty())notice(Call.lastError);return;
    }
   }else{
    int seconds=(int)((now-c.start)/1000);
    time.setText(String.format(java.util.Locale.ROOT,"林泽   %02d:%02d",seconds/60,seconds%60));
    phase.setText(c.state);sub.setText(c.caption);pause.setText(c.paused?"继续":"暂停");
    cut.setEnabled(!c.paused&&c.ready);cut.setAlpha(cut.isEnabled()?1f:.4f);

   }
   timer.postDelayed(this,160);
  }});
 }
 JSONArray files=new JSONArray();
 LinearLayout chips;
 boolean supports,online,loading,uploading;
 String uploadEvent="",uploadQuestion="";
 boolean syncing(){
  if(busy)notice("正在同步，请稍后再试");
  return busy;
 }
 void notice(String message){
  Toast.makeText(this,message,Toast.LENGTH_LONG).show();status.setText(message);
 }
 void pick(boolean pictures){
  if(loading||uploading||Call.active!=null){notice("请先结束连续对话或等待上传完成");return;}
  android.content.Intent i=new android.content.Intent(android.content.Intent.ACTION_OPEN_DOCUMENT);
  i.setType(pictures?"image/*":"*/*");i.addCategory(android.content.Intent.CATEGORY_OPENABLE);
  i.putExtra(android.content.Intent.EXTRA_ALLOW_MULTIPLE,true);
  try{startActivityForResult(i,54);}catch(Exception ex){notice("请启用系统文件选择器");}
 }
 void selected(android.content.Intent data){
  if(data==null||token==null||loading||uploading)return;
  int g=generation;loading=true;status.setText("正在读取附件…");
  JSONArray before=files;
  new Thread(()->{
   try{
    JSONArray next=new JSONArray();int size=0;
    for(int k=0;k<before.length();k++){next.put(before.get(k));size+=before.getJSONObject(k).getString("data").length();}
    android.content.ClipData clip=data.getClipData();
    for(int i=0;i<(clip==null?1:clip.getItemCount());i++){
     if(next.length()>=8)throw new IOException("每次最多 8 个附件，PDF 按页计算");
     android.net.Uri u=clip==null?data.getData():clip.getItemAt(i).getUri();
     JSONArray add=Attachments.load(getContentResolver(),u,8-next.length());
     for(int j=0;j<add.length();j++){
      size+=add.getJSONObject(j).getString("data").length();
      if(size>11500000)throw new IOException("附件合计过大，请分批选择");
      next.put(add.get(j));
     }
    }
    runOnUiThread(()->{if(g==generation){loading=false;files=next;showFiles();}});
   }catch(Exception e){
    String reason=e instanceof IOException&&e.getMessage()!=null&&e.getMessage().matches("^[一-龥].*")?e.getMessage():"无法读取，请检查文件格式、权限或 PDF 密码";
    runOnUiThread(()->{if(g==generation){loading=false;notice(reason);}});
   }
  }).start();
 }
 void showFiles(){
  uploadEvent="";chips.removeAllViews();
  for(int i=0;i<files.length();i++){
   int pos=i;String name=files.optJSONObject(i).optString("name");
   if(name.endsWith(".jpg")){
    byte[] bytes=Base64.decode(files.optJSONObject(i).optString("data"),2);
    android.graphics.BitmapFactory.Options opts=new android.graphics.BitmapFactory.Options();opts.inSampleSize=8;
    ImageView preview=new ImageView(this);
    preview.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(bytes,0,bytes.length,opts));
    preview.setContentDescription("预览"+name);preview.setScaleType(ImageView.ScaleType.CENTER_CROP);
    preview.setOnClickListener(v->{
     ImageView large=new ImageView(this);large.setAdjustViewBounds(true);
     large.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(bytes,0,bytes.length));
     android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this).setView(large).setPositiveButton("关闭",null).create();
     dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);dialog.show();
    });
    chips.addView(preview,dp(44),dp(44));
   }
   Button b=pill(chips,name+"   ×",v->{if(!loading&&!uploading){files.remove(pos);showFiles();}});
   b.setSingleLine();b.setMaxWidth(dp(230));b.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
  }
  chips.setVisibility(files.length()>0?View.VISIBLE:View.GONE);refreshVoice();
 }
 void submitFiles(String q){
  if(!supports){notice("请更新林泽服务端至 0.18，并等待同步完成");return;}
  if(!online){notice("服务端未启用模型，请先配置");return;}
  String question=q.isEmpty()?"请分析这些材料，提炼重点、数据和下一步行动。":q;
  new android.app.AlertDialog.Builder(this).setTitle("发送 "+files.length()+" 份材料？")
   .setMessage("所选附件将上传至你的服务器，提取的文字和图片会交给配置的模型。请先遮住隐私和凭据。PDF 按页转图片，需视觉模型。")
   .setNegativeButton("取消",null).setPositiveButton("发送",(d,w)->{
    if(busy||loading||token==null||files.length()==0){notice("正在同步，请稍后重试");return;}
    if(uploadEvent.isEmpty()||!question.equals(uploadQuestion))uploadEvent=UUID.randomUUID().toString();
    uploadQuestion=question;uploading=true;draft=q;event=UUID.randomUUID().toString();entry.setEnabled(false);
    try{request("/send",new JSONObject().put("event",uploadEvent).put("text",question));}catch(Exception ignored){}
   }).show();
 }
 void chunks(String address,String auth,JSONObject body,String packet)throws Exception{
  byte[] bytes=packet.getBytes("UTF-8");
  if(bytes.length>12*1024*1024)throw new IOException();
  int step=360*1024,count=(bytes.length+step-1)/step;
  for(int i=0;i<count;i++){
   final int part=i+1;runOnUiThread(()->status.setText("上传中 · "+part+" / "+count));
   JSONObject item=new JSONObject().put("event",body.getString("event")).put("part",i)
    .put("chunk",Base64.encodeToString(bytes,i*step,Math.min(step,bytes.length-i*step),Base64.NO_WRAP));
   HttpsURLConnection c=(HttpsURLConnection)new URL(address).openConnection();
   try{
    c.setInstanceFollowRedirects(false);c.setConnectTimeout(10000);c.setReadTimeout(45000);c.setDoOutput(true);
    c.setRequestMethod("POST");c.setRequestProperty("Authorization","Bearer "+auth);c.setRequestProperty("Content-Type","application/json");
    try(OutputStream out=c.getOutputStream()){out.write(item.toString().replace("\\/","/").getBytes("UTF-8"));}
    if(c.getResponseCode()!=200)throw new IOException();
    try(InputStream in=c.getInputStream()){while(in.read()!=-1){}}
   }finally{c.disconnect();}
  }
  StringBuilder digest=new StringBuilder();
  for(byte b:java.security.MessageDigest.getInstance("SHA-256").digest(bytes))digest.append(String.format(java.util.Locale.ROOT,"%02x",b&255));
  body.put("parts",count).put("digest",digest.toString());
 }
 protected void onActivityResult(int request,int result,android.content.Intent data){
  super.onActivityResult(request,result,data);
  if(request==54){if(result==RESULT_OK)selected(data);return;}
  if(request==41 && result==RESULT_OK && data!=null && token!=null){
   java.util.ArrayList<String> words=data.getStringArrayListExtra(android.speech.RecognizerIntent.EXTRA_RESULTS);
   if(words!=null&&!words.isEmpty()&&generation==dictationGeneration&&chat.equals(dictationChat)){
    String before=entry.getText().toString(),wordsText=words.get(0);
    int start=entry.getSelectionStart(),end=entry.getSelectionEnd();
    entry.setText(Feedback.insert(before,start,end,wordsText));
    int pos=Math.min(start,end);
    entry.setSelection(Math.min(entry.length(),(pos<0?before.length():pos)+wordsText.length()));
    entry.requestFocus();
   }
  }
 }
 protected void onDestroy(){
  if(callWindow!=null)callWindow.dismiss();
  generation++;timer.removeCallbacksAndMessages(null);
  if(voice!=null)voice.shutdown();
  super.onDestroy();
 }
 public void onCreate(Bundle b){
  dark=(getResources().getConfiguration().uiMode&0x30)==0x20;
  if(dark){
   setTheme(android.R.style.Theme_Material_NoActionBar);
   INK=0xfff5f5f5;IRIS=0xffffffff;SOFT=0xff2a2a2a;BG=0xff1c1c1c;MUTED=0xff9a9aa0;LINE=0xff2b2b2b;CARD=0xff242424;
  }
  super.onCreate(b);
  getWindow().setStatusBarColor(BG);getWindow().setNavigationBarColor(BG);
  prefs=getSharedPreferences("device",0);
  voice=new android.speech.tts.TextToSpeech(this,s->{
   if(s==0&&voice!=null&&prefs!=null){
    ready=voice.setLanguage(java.util.Locale.CHINESE)>=0;
    if(ready)Call.settings(voice,prefs.getString("speaker",""),prefs.getInt("speed",3));
   }
  });
  host=prefs.getString("host","");
  try{if(!host.isEmpty()){
   Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
   c.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),2)));
   c.updateAAD(host.getBytes("UTF-8"));
   token=new String(c.doFinal(Base64.decode(prefs.getString("token",""),2)),"UTF-8");
  }}catch(Exception ex){prefs.edit().clear().apply();}
  page=new LinearLayout(this);page.setOrientation(1);page.setBackgroundColor(BG);
  page.setOnApplyWindowInsetsListener((v,i)->{
   int edge=Math.max(dp(14),(v.getWidth()-dp(720))/2);v.setPadding(edge,i.getSystemWindowInsetTop()+dp(2),edge,i.getSystemWindowInsetBottom()+dp(16));return i;});
  getWindow().getDecorView().setSystemUiVisibility(dark?0:8208);
  setContentView(page);screen();
  if(token!=null)recover(false);
  if(b==null)openWidget(getIntent());
 }
 LinearLayout widgetTools,widgetSettings;
 protected void onNewIntent(android.content.Intent intent){
  super.onNewIntent(intent);openWidget(intent);
 }
 void openWidget(android.content.Intent intent){
  if(token==null||intent==null||Call.active!=null||widgetTools==null)return;
  String action=intent.getAction(),prefix=getPackageName()+".widget.";
  if((prefix+"chat").equals(action))entry.requestFocus();
  else if((prefix+"tools").equals(action))sheet("工作台",widgetTools);
  else if((prefix+"profile").equals(action))profile(widgetSettings);
 }
 protected void onResume(){super.onResume();visible=true;timer.post(poll);if(Call.active!=null)showCall();}
 protected void onPause(){if(panel!=null)panel.dismiss();if(voice!=null)voice.stop();visible=false;timer.removeCallbacks(poll);super.onPause();}
 int INK=0xff111111,IRIS=0xff111111,SOFT=0xfff2f2f2,BG=0xffffffff,MUTED=0xff6e6e73,LINE=0xffececec,CARD=0xffffffff;
 boolean dark;
 android.graphics.drawable.GradientDrawable shape(int color,int radius){
  android.graphics.drawable.GradientDrawable d=new android.graphics.drawable.GradientDrawable();
  d.setColor(color);d.setCornerRadius(dp(radius));return d;
 }
 android.graphics.drawable.GradientDrawable shapeBorder(int color,int stroke,int radius){
  android.graphics.drawable.GradientDrawable d=shape(color,radius);
  d.setStroke(dp(1),stroke);return d;
 }
 void style(Button b,int bg,int fg){
  b.setMinHeight(dp(48));b.setMinimumHeight(dp(48));b.setAllCaps(false);b.setStateListAnimator(null);b.setTextSize(15);b.setTextColor(fg);
  b.setBackground(new android.graphics.drawable.RippleDrawable(android.content.res.ColorStateList.valueOf(0x22000000),shape(bg,24),null));
  b.setMinWidth(0);b.setMinimumWidth(0);b.setPadding(dp(12),0,dp(12),0);
 }
 Button pill(LinearLayout row,String title,View.OnClickListener fn){
  Button b=new Button(this);style(b,SOFT,IRIS);b.setText(title);b.setOnClickListener(fn);
  LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-2,dp(48));lp.setMargins(dp(3),dp(4),dp(3),dp(4));row.addView(b,lp);return b;
 }
 int picture(String name){
  return getResources().getIdentifier(name,"drawable",getPackageName());
 }
 class Mark extends ImageView {
  Mark(){
   super(Main.this);setImageResource(picture("portrait"));
   setScaleType(ScaleType.CENTER_CROP);
   setBackground(shape(SOFT,100));setClipToOutline(true);
   setContentDescription("林泽");
  }
 }
 void dockButton(LinearLayout row,String name,View.OnClickListener action){
  Button b=new Button(this);style(b,0,name.equals("对话")?IRIS:MUTED);
  b.setPadding(0,0,0,0);b.setTextSize(14);b.setText(name);b.setOnClickListener(action);
  row.addView(b,new LinearLayout.LayoutParams(0,dp(48),1));
 }
 void profile(LinearLayout settings){
  android.app.Dialog d=new android.app.Dialog(this);
  d.requestWindowFeature(Window.FEATURE_NO_TITLE);
  ScrollView scroll=new ScrollView(this);
  LinearLayout content=new LinearLayout(this);content.setOrientation(1);
  content.setBackgroundColor(BG);scroll.addView(content);
  ImageView cover=new ImageView(this);cover.setImageResource(picture("campus"));
  cover.setScaleType(ImageView.ScaleType.CENTER_CROP);
  content.addView(cover,-1,dp(180));
  label(content,"林泽  LinZe",22).setTypeface(null,1);
  label(content,"当前会话 · "+chatTitle.getText(),15);
  LinearLayout links=new LinearLayout(this);content.addView(links);
  dockButton(links,"切换会话",v->{d.dismiss();selectChat();});
  dockButton(links,"团队进度",v->{d.dismiss();sendText("团队进度");});
  dockButton(links,"设置",v->{d.dismiss();sheet("设置",settings);});
  d.setContentView(scroll);d.show();
  d.getWindow().setLayout(Math.min(getResources().getDisplayMetrics().widthPixels,dp(480)),-2);
 }
 class Icon extends Button {
  String kind;
  Icon(LinearLayout row,String k,String desc,View.OnClickListener fn){
   super(Main.this);kind=k;setContentDescription(desc);style(this,0,INK);
   setOnClickListener(fn);row.addView(this,dp(48),dp(48));
  }
  protected void onDraw(android.graphics.Canvas c){
   float d=getWidth()/48f;c.scale(d,d);c.translate(24,24);
   android.graphics.Paint p=new android.graphics.Paint(1);
   p.setColor(INK);p.setStrokeWidth(2);p.setStrokeCap(android.graphics.Paint.Cap.ROUND);
   switch(kind){
    case "menu":c.drawLine(-9,-4,9,-4,p);c.drawLine(-9,4,3,4,p);break;
    case "more":for(int i=-1;i<=1;i++)c.drawCircle(i*7,0,1.7f,p);break;
    case "plus":c.drawLine(-9,0,9,0,p);c.drawLine(0,-9,0,9,p);break;
    case "mic":
     p.setStyle(android.graphics.Paint.Style.STROKE);
     c.drawRoundRect(-4,-10,4,3,4,4,p);c.drawArc(-8,-8,8,7,0,180,false,p);c.drawLine(0,7,0,10,p);break;
    default:
     p.setColor(kind.equals("send")?INK:0xff2563eb);c.drawCircle(0,0,18,p);p.setColor(kind.equals("send")?BG:-1);
     if(kind.equals("send")){
      c.drawLine(0,7,0,-7,p);c.drawLine(-6,-1,0,-7,p);c.drawLine(6,-1,0,-7,p);
     }else if(Call.active!=null)c.drawRoundRect(-5,-5,5,5,2,2,p);
     else{int[] h={3,7,10,6,3};for(int i=0;i<5;i++)c.drawLine(i*4-8,-h[i],i*4-8,h[i],p);}
   }
  }
 }
 void welcome(){
  LinearLayout intro=new LinearLayout(this);intro.setOrientation(1);intro.setGravity(Gravity.CENTER);
  feed.addView(intro,-1,-2);intro.setPadding(0,dp(16),0,dp(56));
  intro.addView(new Mark(),dp(60),dp(60));
  TextView hello=label(intro,"今天想聊点什么？",24);hello.setGravity(17);hello.setTypeface(null,1);
  hello.setPadding(0,dp(14),0,0);
 }
 void message(String text,boolean mine){
  TextView v=new TextView(this);v.setText(text);v.setTextSize(15.5f);v.setTextColor(INK);v.setLineSpacing(dp(4),1);
  v.setTextIsSelectable(true);v.setPadding(dp(15),dp(10),dp(15),dp(10));
  LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(-2,-2);
  lp.gravity=mine?Gravity.END:Gravity.START;lp.setMargins(mine?dp(40):0,dp(6),mine?0:dp(12),dp(10));
  if(mine){v.setBackground(shape(SOFT,20));v.setTextColor(INK);}
  else{
   LinearLayout id=new LinearLayout(this);id.setGravity(16);feed.addView(id);id.addView(new Mark(),dp(28),dp(28));
   label(id,"林泽",13).setTypeface(null,1);v.setBackground(null);v.setPadding(dp(4),dp(4),dp(8),dp(6));
  }
  feed.addView(v,lp);
 }
 void sheet(String name,LinearLayout options){
  android.app.Dialog d=new android.app.Dialog(this);d.requestWindowFeature(Window.FEATURE_NO_TITLE);
  ScrollView wrap=new ScrollView(this);LinearLayout list=new LinearLayout(this);list.setOrientation(1);
  wrap.addView(list);wrap.setPadding(dp(16),dp(10),dp(16),dp(30));
  View handle=new View(this);handle.setBackground(shape(0xffdedfe3,4));
  LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(dp(36),dp(4));lp.gravity=1;list.addView(handle,lp);
  label(list,name,20).setTypeface(null,1);
  wrap.setBackground(shape(BG,26));d.setContentView(wrap);d.setTitle(name);
  if(options.getChildCount()>5||name.equals("切换会话")){
   EditText search=new EditText(this);search.setSingleLine();search.setHint(name.equals("切换会话")?"查找会话":"查找操作");
   search.setHintTextColor(MUTED);search.setTextColor(INK);search.setTextSize(16);
   search.setBackground(shape(SOFT,14));search.setPadding(dp(14),0,dp(14),0);
   list.addView(search,-1,dp(48));
   TextView empty=label(list,"没有匹配的项目",14);empty.setTextColor(MUTED);empty.setVisibility(View.GONE);
   search.addTextChangedListener(new android.text.TextWatcher(){
    public void beforeTextChanged(CharSequence s,int a,int b,int c){}
    public void onTextChanged(CharSequence s,int a,int b,int c){}
    public void afterTextChanged(android.text.Editable e){
     int shown=0;
     for(int n=list.indexOfChild(empty)+1;n<list.getChildCount();n++){
      View row=list.getChildAt(n);
      boolean visible=row instanceof Button?Feedback.matches(((Button)row).getText().toString(),e.toString()):e.length()==0;
      row.setVisibility(visible?View.VISIBLE:View.GONE);
      if(visible&&row instanceof Button)shown++;
     }
     empty.setVisibility(shown==0?View.VISIBLE:View.GONE);
     wrap.scrollTo(0,0);
    }
   });
   d.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN|WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
  }
  for(int i=0;i<options.getChildCount();i++){
   Button original=(Button)options.getChildAt(i);
   String text=original.getText().toString();
   boolean danger=text.matches("停止所有任务|断开本机连接");
   if(danger||text.equals("工作现场")){
    View rule=new View(this);rule.setBackgroundColor(SOFT);list.addView(rule,-1,dp(1));
   }
   Button b=new Button(this);style(b,0,danger?0xffbe3547:INK);b.setGravity(16|Gravity.START);b.setTextSize(16);
   b.setText(text);b.setOnClickListener(v->{d.dismiss();original.performClick();});list.addView(b,-1,dp(54));
  }
  Window w=d.getWindow();w.setBackgroundDrawableResource(android.R.color.transparent);w.setGravity(Gravity.BOTTOM);w.setDimAmount(.24f);
  d.show();w.setLayout(Math.min(getResources().getDisplayMetrics().widthPixels,dp(540)),-2);
 }
 String chat="",dictationChat="";
 int dictationGeneration=-1;
 JSONArray chats;
 TextView chatTitle;
 boolean canSwitch(){
  if(busy||loading||uploading||Call.active!=null||files.length()>0||entry.length()>0){
   notice("请先结束通话、处理草稿或等待同步完成");return false;
  }
  return true;
 }
 void switchChat(String id){
  if(!canSwitch())return;
  chat=id;browsing=false;last=latest="";feed.removeAllViews();
  chatTitle.setText("同步中…");request("/history",new JSONObject());
 }
 void nameChat(boolean rename){
  if(!canSwitch())return;
  EditText title=new EditText(this);title.setSingleLine();title.setHint("会话名，最多 60 字");
  if(rename)title.setText(chatTitle.getText());
  new android.app.AlertDialog.Builder(this).setTitle(rename?"改名":"新会话 · 共用私人空间记忆").setView(title)
   .setNegativeButton("取消",null).setPositiveButton("保存",(d,w)->{
    String value=title.getText().toString().trim();
    if(!canSwitch()||value.isEmpty())return;
    try{request("/control",new JSONObject().put("action","chat").put("chat",rename?chat:"").put("title",value));}
    catch(JSONException ignored){}
   }).show();
 }
 void selectChat(){
  if(chats==null){notice("请先同步或升级服务端");return;}
  LinearLayout list=new LinearLayout(this);list.setOrientation(1);
  action(list,"＋ 新会话",v->nameChat(false));
  if(!chat.isEmpty())action(list,"修改当前会话名称",v->nameChat(true));
  action(list,"默认会话",v->switchChat(""));
  for(int i=0;i<chats.length();i++){
   JSONObject row=chats.optJSONObject(i);
   if(row==null)continue;
   String id=row.optString("id");
   boolean pinned=row.optInt("pinned",0)==1;
   if(id.equals(chat)&&row.has("pinned")){
    action(list,pinned?"取消当前会话置顶":"置顶当前会话",v->{
     if(syncing())return;
     try{request("/control",new JSONObject().put("action","pinChat").put("chat",id).put("pinned",!pinned));}
     catch(Exception e){notice("未能修改置顶状态");}
    });
   }
   action(list,(pinned?"★  ":"")+row.optString("title")+(id.equals(chat)?" · 当前":""),v->switchChat(id));
  }
  sheet("切换会话",list);
 }
 void screen(){
  widgetTools=widgetSettings=null;chat="";chats=null;
  browsing=false;
  files=new JSONArray();loading=uploading=supports=online=false;uploadEvent="";page.removeAllViews();last="";
  if(token==null){
   page.addView(new Mark(),dp(58),dp(58));
   label(page,"连接林泽",26).setTypeface(null,1);
   status=label(page,"输入你的服务器地址和配对码",14);
   EditText url=input("https://你的专用域名");url.setSingleLine();url.setText(host);
   EditText code=input("24 位一次性配对码");code.setSingleLine();code.setInputType(129);
   button("配对设备",v->{
    if(syncing())return;
    String address=url.getText().toString().trim(),val=code.getText().toString().trim();
    String error=Feedback.validate(address,val);
    if(!error.isEmpty()){status.setText(error);return;}
    try{
     host=address.replaceFirst("/$","");
     request("/pair",new JSONObject().put("code",val).put("label",Build.MODEL));
    }catch(Exception ex){status.setText("无法提交配对，请稍后重试");}
   });
   label(page,"在电脑端打开「通讯」，生成 5 分钟有效的配对码。仅连接你信任的服务器。",15);
  }else{
   LinearLayout bar=new LinearLayout(this),audio=new LinearLayout(this),top=new LinearLayout(this);
   bar.setOrientation(1);audio.setOrientation(1);top.setGravity(16);page.addView(top);
   LinearLayout settings=new LinearLayout(this);settings.setOrientation(1);
   widgetTools=bar;widgetSettings=settings;
   new Icon(top,"menu","工作台",v->sheet("工作台",bar));
   Mark portrait=new Mark();top.addView(portrait,dp(48),dp(48));
   portrait.setPadding(dp(5),dp(5),dp(5),dp(5));portrait.setOnClickListener(v->profile(settings));portrait.setContentDescription("林泽主页");
   TextView name=label(top,"林泽",17);name.setGravity(17);name.setTypeface(null,1);name.setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
   chatTitle=name;name.setSingleLine();name.setEllipsize(android.text.TextUtils.TruncateAt.END);
   name.setOnClickListener(v->selectChat());
   action(bar,"切换会话",v->selectChat());
   new Icon(top,"more","设置",v->sheet("设置",settings));
   status=label(page,"正在同步",13);status.addTextChangedListener(new android.text.TextWatcher(){public void beforeTextChanged(CharSequence s,int a,int b,int c){}public void afterTextChanged(android.text.Editable e){}public void onTextChanged(CharSequence s,int a,int b,int c){status.setVisibility(View.VISIBLE);}});status.setTextColor(MUTED);
   scroll=new ScrollView(this);feed=new LinearLayout(this);feed.setOrientation(1);scroll.addView(feed);
   scroll.setFillViewport(true);feed.setGravity(Gravity.CENTER_VERTICAL);
   page.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
   chips=new LinearLayout(this);chips.setGravity(16);HorizontalScrollView tray=new HorizontalScrollView(this);tray.addView(chips);page.addView(tray);
   LinearLayout compose=new LinearLayout(this);compose.setGravity(16);compose.setBackground(shapeBorder(CARD,LINE,28));
   compose.setPadding(dp(4),dp(4),dp(4),dp(4));page.addView(compose);
   LinearLayout quick=new LinearLayout(this);quick.setOrientation(1);
   new Icon(compose,"plus","快捷操作",v->sheet("快捷操作",quick));
   action(quick,"选择图片",v->pick(true));action(quick,"上传文件",v->pick(false));
   for(String title:new String[]{"帮我起草一封邮件","把下面的内容整理成会议纪要","帮我规划今天的工作"})
    action(quick,title,v->{entry.getText().insert(Math.max(0,entry.getSelectionStart()),title+"，");entry.requestFocus();
     getSystemService(android.view.inputmethod.InputMethodManager.class).showSoftInput(entry,0);});
   entry=new EditText(this);entry.setHint("发消息给林泽");entry.setTextSize(16);entry.setTextColor(INK);entry.setHintTextColor(MUTED);
   entry.setMaxLines(4);entry.setBackground(null);entry.setPadding(dp(8),dp(8),dp(6),dp(8));
   compose.addView(entry,new LinearLayout.LayoutParams(0,-2,1));
   Icon mic=new Icon(compose,"mic","语音输入",v->audio.getChildAt(0).performClick());
   mic.setOnLongClickListener(v->{sheet("语音与朗读",audio);return true;});
   talk=new Icon(compose,"voice","连续对话",null);
   Icon send=new Icon(compose,"send","发送消息",v->{
    if(busy){status.setText("同步中，请稍后再发");return;}
    String text=entry.getText().toString().trim();
    if(loading){notice("正在准备附件");return;}
    if(files.length()>0){submitFiles(text);return;}
    if(text.isEmpty())return;
    if(!text.equals(draft)){draft=text;event=UUID.randomUUID().toString();}
    try{request("/send",new JSONObject().put("text",text).put("event",event));}catch(Exception ignored){}
   });
   send.setVisibility(View.GONE);
   entry.addTextChangedListener(new android.text.TextWatcher(){
    public void beforeTextChanged(CharSequence s,int a,int b,int c){}
    public void onTextChanged(CharSequence s,int a,int b,int c){}
    public void afterTextChanged(android.text.Editable e){refreshVoice();}
   });
   LinearLayout dock=new LinearLayout(this);page.addView(dock,-1,-2);
   dockButton(dock,"对话",v->scroll.fullScroll(View.FOCUS_DOWN));
   dockButton(dock,"今天",v->sendText("今日简报"));
   dockButton(dock,"工作台",v->sheet("工作台",bar));
   dockButton(dock,"我的",v->profile(settings));
   action(bar,"语音与朗读",v->sheet("语音设置",audio));
   action(settings,"通话音色和语速",v->voiceOptions());
   action(settings,"查看未确认发送",v->recover(true));
   action(settings,"模型管理",v->models(new JSONObject()));
   action(settings,"检查服务端更新",v->sendText("检查更新"));
   action(settings,"模型用量",v->sendText("用量报告"));
   action(bar,"团队进度",v->sendText("团队进度"));
   action(bar,"复盘最近的想法",v->sendText("主动复盘"));
   action(bar,"工作现场",v->remote("view","",0,0));
   action(settings,"即时提醒",v->{
    IntentLive();
   });
   action(bar,"查看共享截图",v->{if(!syncing())request("/frame",new JSONObject());});
   action(bar,"停止所有任务",v->control("","stop","停止所有私人分区排队和运行中的任务？已发出的请求可能继续计费。"));
   action(audio,"语音输入",v->{
    dictationChat=chat;dictationGeneration=generation;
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
   action(audio,"停止朗读",v->voice.stop());
   talk.setOnClickListener(v->startVoice());
   action(settings,"定期提醒",v->{
    if(getSystemService(android.app.job.JobScheduler.class).getPendingJob(11)!=null){
     getSystemService(android.app.job.JobScheduler.class).cancel(11);
     status.setText("后台检查已关闭");return;
    }
    if(Build.VERSION.SDK_INT>=33)requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},3);
    getSystemService(android.app.job.JobScheduler.class).schedule(new android.app.job.JobInfo.Builder(11,
      new android.content.ComponentName(this,Updates.class)).setRequiredNetworkType(1).setPeriodic(900000L).build());
    status.setText("已安排定期检查，提醒取决于系统权限和省电策略");
   });
   action(settings,"断开本机连接",v->new android.app.AlertDialog.Builder(this).setMessage("断开后需要重新配对，确定继续？").setNegativeButton("取消",null).setPositiveButton("断开",(dialog,index)->{if(uploading||loading){notice("请等待附件处理完毕");return;}getSystemService(android.app.job.JobScheduler.class).cancel(11);stopService(new android.content.Intent(this,Live.class));stopTalk();latest="";generation++;busy=false;token=null;draft="";prefs.edit().clear().apply();screen();}).show());
  }
 }
 void IntentLive(){
  android.content.Intent i=new android.content.Intent(this,Live.class);
  if(Live.enabled){stopService(i);status.setText("即时提醒已停用");return;}
  if(Build.VERSION.SDK_INT>=33&&checkSelfPermission("android.permission.POST_NOTIFICATIONS")!=0){
   requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"},4);status.setText("授权后再次点击即时提醒");return;
  }
  try{startForegroundService(i);}catch(RuntimeException e){notice("系统未允许开启即时提醒，请检查通知和后台权限");}
 }
 void action(LinearLayout parent,String name,View.OnClickListener fn){
  Button b=pill(parent,name,fn);b.setTag(fn);if(parent.getOrientation()==1)b.getLayoutParams().width=-1;
 }
 void sendText(String text){
  if(syncing())return;
  try{request("/send",new JSONObject().put("text",text).put("event",UUID.randomUUID().toString()));}catch(Exception ignored){}
 }
 void control(String id,String op,String message){
  new android.app.AlertDialog.Builder(this).setMessage(message).setNegativeButton("返回",null)
   .setPositiveButton("确定",(d,w)->{
    if(!syncing())try{request("/control",new JSONObject().put("job",id).put("action",op));}catch(Exception ignored){}
   }).show();
 }
 android.app.AlertDialog panel;
 ImageView monitor;
 TextView caption;
 String nonce="";
 void remote(String act,String input,double x,double y){
  if(syncing())return;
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
 boolean browsing;
 void older(String cursor){
  if(busy||loading||uploading){notice("正在同步，请稍后再试");return;}
  try{
   JSONObject data=new JSONObject();
   if(cursor!=null)data.put("before",cursor);
   request("/history",data);
  }catch(Exception e){notice("无法读取历史");}
 }
 void models(JSONObject body){
  if(busy||loading||uploading){notice("同步中，请稍后再试");return;}
  request("/models",body);
 }
 EditText modelInput(LinearLayout parent,String hint){
  EditText field=new EditText(this);field.setHint(hint);field.setSingleLine();
  field.setSaveEnabled(false);parent.addView(field);return field;
 }
 void modelForm(String existing){
  LinearLayout form=new LinearLayout(this);form.setOrientation(1);form.setPadding(dp(20),0,dp(20),0);
  ScrollView wrap=new ScrollView(this);wrap.addView(form);
  EditText vendor=modelInput(form,"厂商名称"),url=modelInput(form,"HTTPS API 地址");
  Spinner kind=new Spinner(this);
  kind.setAdapter(new ArrayAdapter<String>(this,android.R.layout.simple_spinner_dropdown_item,new String[]{"OpenAI","Anthropic"}));form.addView(kind);
  EditText secret=modelInput(form,"API 密钥");
  secret.setInputType(129);secret.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
  EditText name=modelInput(form,"模型名称");
  if(existing!=null){vendor.setText(existing);vendor.setEnabled(false);url.setVisibility(8);kind.setVisibility(8);secret.setVisibility(8);}
  android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this).setTitle(existing==null?"添加厂商":"添加模型")
   .setView(wrap).setNegativeButton("取消",null).setPositiveButton("保存",(d,w)->{
    try{
     JSONObject body=new JSONObject().put("vendor",vendor.getText().toString()).put("name",name.getText().toString())
      .put("op",existing==null?"create":"add");
     if(existing==null)body.put("kind",kind.getSelectedItemPosition()==0?"openai":"anthropic")
      .put("key",secret.getText().toString()).put("url",url.getText().toString());
     secret.setText("");models(body);
    }catch(Exception e){notice("请检查厂商信息");}
   }).create();
  dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);dialog.show();
 }
 void modelList(JSONObject data)throws Exception{
  LinearLayout options=new LinearLayout(this);options.setOrientation(1);
  action(options,"＋ 添加厂商",v->modelForm(null));
  JSONArray list=data.getJSONArray("vendors"),selected=data.optJSONArray("active");
  for(int i=0;i<list.length();i++){
   JSONObject item=list.getJSONObject(i);
   String vendor=item.getString("vendor"),url=item.getString("url");
   action(options,vendor+" · 添加模型",v->modelForm(vendor));
   JSONArray names=item.getJSONArray("models");
   for(int j=0;j<names.length();j++){
    String name=names.getString(j);
    boolean chosen=selected!=null&&vendor.equals(selected.optString(0))&&name.equals(selected.optString(1));
    action(options,(chosen?"当前主模型 · ":"启用 · ")+name,v->new android.app.AlertDialog.Builder(this)
     .setMessage("新任务和相关记忆可能发往 "+url+" 并产生费用。启用 "+name+"？").setNegativeButton("取消",null)
     .setPositiveButton("启用",(d,w)->{try{models(new JSONObject().put("op","use").put("vendor",vendor).put("name",name));}
      catch(Exception e){notice("未能切换模型");}}).show());
   }
  }
  action(options,"恢复启动配置",v->{try{models(new JSONObject().put("op","reset"));}catch(Exception e){notice("未能恢复");}});
  sheet("模型管理",options);
 }
 void recover(boolean manual){
  if(token==null||Call.active!=null){if(manual)notice("请先结束通话");return;}
  int g=generation;
  String server=host,auth=token;
  new Thread(()->{
   try{
    Outbox box=new Outbox(getNoBackupFilesDir(),server,auth,key());
    String[] pending=box.read();
    runOnUiThread(()->{
     if(g!=generation||isDestroyed())return;
     if(pending==null){if(manual)notice("没有未确认的发送");return;}
     String text=pending[2];
     new android.app.AlertDialog.Builder(this).setTitle("上次发送尚未确认")
      .setMessage((pending[1].isEmpty()?"":"含附件 · ")+text.substring(0,Math.min(120,text.length()))+
       "\n请先核对历史。重试沿用原编号。放弃只清除本机记录，无法取消已登记的任务。")
      .setNegativeButton("稍后",null)
      .setNeutralButton("放弃本机记录",(dialog,i)->{
       if(g!=generation||busy||Call.active!=null){notice("请稍后再试");return;}
       draft=event=uploadEvent="";
       new Thread(()->{try{box.clear(pending[0]);}catch(Exception e){
        runOnUiThread(()->notice("未能清除本机记录"));}}).start();
      })
      .setPositiveButton("按原编号重试",(dialog,i)->{
       if(g!=generation||busy||loading||Call.active!=null){notice("请稍后从设置重试");return;}
       try{request("/send",new JSONObject().put("event",pending[0]).put("text",text),pending[1]);}
       catch(Exception e){notice("未能恢复请求");}
      }).show();
    });
   }catch(Exception e){runOnUiThread(()->{
    if(g!=generation||isDestroyed())return;
    new android.app.AlertDialog.Builder(this).setTitle("无法读取待确认请求")
     .setMessage("没有自动重发。请核对聊天历史。隔离后保留损坏密文，不能撤销已登记的任务。")
     .setNegativeButton("返回",null).setPositiveButton("隔离损坏记录",(dialog,index)->new Thread(()->{
      try{new Outbox(getNoBackupFilesDir(),server,auth,key()).quarantine();}
      catch(Exception failure){runOnUiThread(()->notice("隔离失败，请检查存储或密钥"));}}
     ).start()).show();
   });}
  }).start();
 }
 void request(String path,JSONObject body){request(path,body,null);}
 void request(String path,JSONObject body,String replay){
  boolean sending=path.equals("/send"),attached=uploading&&sending;busy=true;int g=generation;String server=host,address=server+path,auth=token;
  String selected=chat;
  new Thread(()->{
   HttpsURLConnection c=null;
   try{
    if(path.equals("/history")||sending)body.put("chat",selected);
    Outbox box=null;
    if(sending){
     box=new Outbox(getNoBackupFilesDir(),server,auth,key());
     String packet=replay!=null?replay:attached?files.toString():"";
     if(replay==null)box.stage(body.getString("event"),body.getString("text"),packet,selected);
     else {
      String[] saved=box.read();
      if(saved==null||!saved[0].equals(body.getString("event")))throw new IOException();
      body.put("chat",saved.length>3?saved[3]:"");
     }
     if(!packet.isEmpty())chunks(address,auth,body,packet);
    }
    c=(HttpsURLConnection)new URL(address).openConnection();c.setInstanceFollowRedirects(false);
    c.setConnectTimeout(8000);c.setReadTimeout(15000);c.setDoOutput(true);c.setRequestMethod("POST");
    c.setRequestProperty("Content-Type","application/json");
    if(auth!=null)c.setRequestProperty("Authorization","Bearer "+auth);
    try(OutputStream out=c.getOutputStream()){out.write(body.toString().getBytes("UTF-8"));}
    if(c.getResponseCode()==401&&c.getHeaderField("WWW-Authenticate")==null)throw new SecurityException();
    if(c.getResponseCode()==409)throw new Outbox.Pending();
    if(c.getResponseCode()!=200)throw new IOException();
    ByteArrayOutputStream buf=new ByteArrayOutputStream();
    try(InputStream in=c.getInputStream()){byte[] b=new byte[8192];int n;
     while((n=in.read(b))!=-1){buf.write(b,0,n);if(buf.size()>5000000)throw new IOException();}}
    JSONObject res=new JSONObject(buf.toString("UTF-8"));
    if(sending){
     if(res.getString("job").isEmpty())throw new IOException();
     box.clear(body.getString("event"));
    }
    runOnUiThread(()->{
     if(g!=generation||isDestroyed())return;busy=false;
     try{
      if(path.equals("/pair")){save(res.getString("token"));screen();request("/history",new JSONObject());}
      else if(path.equals("/models"))modelList(res);
      else if(path.equals("/workspace"))picture(res);
      else if(path.equals("/frame")){
       byte[] raw=Base64.decode(res.getString("image"),2);
       if(raw.length==0){status.setText("电脑端尚未分享截图或已失效");return;}
       ImageView image=new ImageView(this);
       image.setImageBitmap(android.graphics.BitmapFactory.decodeByteArray(raw,0,raw.length));
       android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this).setView(image).setPositiveButton("关闭",null).create();
       dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);dialog.show();
      }
      else if(path.equals("/control")){
       if(body.optString("action").equals("chat"))switchChat(res.getString("id"));
       else{
        if(body.optString("action").equals("pinChat"))notice(res.getBoolean("pinned")?"已置顶会话":"已取消置顶");
        request("/history",new JSONObject());
       }
      }
      else if(path.equals("/send")){
       boolean sameUpload=body.optString("event").equals(uploadEvent);
       if(attached||sameUpload){uploading=false;entry.setEnabled(true);files=new JSONArray();showFiles();}
       if((sameUpload||body.optString("event").equals(event))&&entry.getText().toString().trim().equals(draft))entry.setText("");
       draft=event="";request("/history",new JSONObject());
      }else{
       chats=res.optJSONArray("chats");
       chatTitle.setText(chats==null?"林泽":"默认会话");
       if(chats!=null)for(int n=0;n<chats.length();n++){
        JSONObject row=chats.getJSONObject(n);
        if(chat.equals(row.getString("id")))chatTitle.setText(row.getString("title"));
       }
       supports=res.optInt("attachments")==1;online=res.optBoolean("modelOnline");
       JSONArray msgs=res.getJSONArray("messages");status.setText("已连接");status.setVisibility(View.GONE);
       browsing=body.has("before");
       if(last.equals(res.toString()))return;last=res.toString();feed.removeAllViews();running=false;latest="";
       feed.setGravity(msgs.length()==0?16:48);if(msgs.length()==0)welcome();
       if(!res.isNull("older"))action(feed,"查看更早消息",v->older(res.optString("older")));
       if(browsing)action(feed,"回到最新消息",v->older(null));
       for(int i=0;i<msgs.length();i++){
        JSONObject m=msgs.getJSONObject(i);message(m.getString("text"),true);
        String raw=m.getString("answer");
        String a=Feedback.reply(m.optString("status"),raw);
        if(!raw.isEmpty()&&!"working".equals(m.optString("status")))latest=a;
        message(a,false);
        String id=m.optString("id"),state=m.optString("status");
        if(!m.isNull("fileShared")){
         boolean shared=m.optBoolean("fileShared");
         action(feed,shared?"停止共享附件":"共享给网页",v->control(id,shared?"unshareFile":"shareFile",
          shared?"停止网页后续访问？已发出的请求和历史记录会保留。":"允许私人空间网页在本会话使用这份附件追问模型？"));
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
       if(msgs.length()>0)scroll.post(()->scroll.fullScroll(browsing?View.FOCUS_UP:View.FOCUS_DOWN));
      }
     }catch(Exception ex){status.setText("响应或设备存储异常");}
    });
   }catch(Exception ex){runOnUiThread(()->{
    if(g!=generation||isDestroyed())return;busy=false;
    if(attached){uploading=false;entry.setEnabled(true);}
    if(path.equals("/models")&&!(ex instanceof SecurityException)){
     notice("操作未完成。请在网页通讯中授权模型管理，并检查地址和加密依赖。");return;
    }
    if(sending&&!(ex instanceof SecurityException)){
     notice(ex instanceof Outbox.Pending?"有未确认的发送或编号冲突，请先核对历史":"发送未确认，请检查网络、存储和内容。可在设置中恢复");
     recover(false);return;
    }
    if(path.equals("/workspace")&&!(ex instanceof SecurityException)){
     if(panel!=null)panel.dismiss();
     status.setText("请在电脑端通讯页授权，或检查 /workspace 转发。若操作结果不明，请刷新确认。");return;
    }
    if(path.equals("/pair")&&ex instanceof SecurityException){status.setText(Feedback.denied(path));return;}
    stopTalk();if(ex instanceof SecurityException){token=null;prefs.edit().clear().apply();screen();status.setText(Feedback.denied(path));}
    else status.setText("连接失败，请检查网络、证书或地址");
   });}finally{if(c!=null)c.disconnect();}
  }).start();
 }
}
