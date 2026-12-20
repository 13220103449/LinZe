package cn.linze.pilot;

import java.util.UUID;

/** One utterance per event, even when a reply is lost. */
final class Conversation {
 static boolean headset(int type){
  // Wired headset/headphones, Bluetooth SCO/A2DP, USB headset, BLE headset.
  return type==3||type==4||type==7||type==8||type==22||type==26;
 }
 static boolean canUseAudio(int mode,boolean granted){
  return mode==0&&granted;
 }
 String proposed="";
 long until;
 static String clean(String s){return s.trim().replaceAll("[。！？！?，,.\\s]+$","");}
 static boolean end(String s){return clean(s).matches("挂断|结束通话|结束对话|退出通话|停止");}
 String interpret(String text,long now){
  String s=clean(text);
  if(!proposed.isEmpty()){
   String original=proposed;proposed="";
   if(now>until)return "提示 确认已超时，没有派单。";
   if(s.matches("确认派单|确认交给团队"))return "任务 "+original;
   return "提示 已取消派单。请继续说。";
  }
  if(s.matches("确认派单|确认交给团队"))return "提示 当前没有需要确认的任务。";
  if(s.matches("^(交给团队|帮我派单|请团队处理|安排任务).*")){
   proposed=s.replaceFirst("^(交给团队|帮我派单|请团队处理|安排任务)[\\s，,：:。]*","");
   if(proposed.isEmpty()||proposed.length()>240){proposed="";return "提示 请说交给团队，再说一句简短的任务。";}
   until=now+60000;
   return "提示 "+proposed+"。要交给团队吗？同意请说确认派单，其他回答会取消。";
  }
  if(s.equals("查看团队进度")||s.equals("团队进度"))return "团队进度";
  return "语音聊天 "+text.trim();
 }
 static final class Delivery {
  final String event=UUID.randomUUID().toString(),text;
  Delivery(String value){text=value;}
  boolean background(){return text.startsWith("任务 ");}
 }
}
