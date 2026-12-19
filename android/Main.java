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
 boolean busy,visible;
 int generation;
 final Handler timer=new Handler(Looper.getMainLooper());
 final Runnable poll=new Runnable(){public void run(){
  if(visible && token!=null && !busy)request("/history",new JSONObject());
  if(visible)timer.postDelayed(this,5000);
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
 SecretKey key() throws Exception{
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
 public void onCreate(Bundle b){
  super.onCreate(b);
  prefs=getSharedPreferences("device",0);host=prefs.getString("host","");
  try{if(!host.isEmpty()){
   Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
   c.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),2)));
   c.updateAAD(host.getBytes("UTF-8"));
   token=new String(c.doFinal(Base64.decode(prefs.getString("token",""),2)),"UTF-8");
  }}catch(Exception ex){prefs.edit().clear().apply();}
  page=new LinearLayout(this);page.setOrientation(1);page.setBackgroundColor(0xfff6f6ef);
  page.setOnApplyWindowInsetsListener((v,i)->{
   v.setPadding(dp(18),i.getSystemWindowInsetTop()+dp(8),dp(18),i.getSystemWindowInsetBottom()+dp(8));return i;});
  setContentView(page);screen();
 }
 protected void onResume(){super.onResume();visible=true;timer.post(poll);}
 protected void onPause(){visible=false;timer.removeCallbacks(poll);super.onPause();}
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
   button("断开本机连接",v->{generation++;busy=false;token=null;draft="";prefs.edit().clear().apply();screen();});
  }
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
      else if(path.equals("/send")){
       if(entry.getText().toString().trim().equals(draft))entry.setText("");
       draft="";request("/history",new JSONObject());
      }else{
       JSONArray msgs=res.getJSONArray("messages");status.setText("已连接 · 最近 30 条私人对话");
       if(last.equals(msgs.toString()))return;last=msgs.toString();feed.removeAllViews();
       if(msgs.length()==0)label(feed,"你好，我是林泽。",18);
       for(int i=0;i<msgs.length();i++){
        JSONObject m=msgs.getJSONObject(i);label(feed,"我   "+m.getString("text"),16).setBackgroundColor(0xffdcebe2);
        String a=m.getString("answer");label(feed,"林泽   "+(a.isEmpty()?m.getString("status"):a),16).setTextIsSelectable(true);
       }
       scroll.post(()->scroll.fullScroll(View.FOCUS_DOWN));
      }
     }catch(Exception ex){status.setText("响应或设备存储异常");}
    });
   }catch(Exception ex){runOnUiThread(()->{
    if(g!=generation||isDestroyed())return;busy=false;
    if(ex instanceof SecurityException){token=null;prefs.edit().clear().apply();screen();status.setText("授权失效，请重新配对");}
    else status.setText("连接失败，请检查网络、证书或地址");
   });}finally{if(c!=null)c.disconnect();}
  }).start();
 }
}
