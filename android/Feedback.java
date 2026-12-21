package cn.linze.pilot;

import java.net.URI;

final class Feedback {
 static boolean matches(String title,String query){
  return title.toLowerCase(java.util.Locale.ROOT).contains(query.trim().toLowerCase(java.util.Locale.ROOT));
 }
 static String insert(String before,int start,int end,String words){
  if(start<0||end<0||Math.max(start,end)>before.length())return before+words;
  return before.substring(0,Math.min(start,end))+words+before.substring(Math.max(start,end));
 }
 static String validate(String address,String code){
  if(!address.regionMatches(true,0,"https://",0,8))return "地址需以 https:// 开头";
  try{
   URI uri=new URI(address);
   if(uri.getHost()==null||uri.getUserInfo()!=null||uri.getPort()==0||uri.getPort()>65535||
      uri.getQuery()!=null||uri.getFragment()!=null||!uri.getRawPath().matches("/?"))
    return "请检查服务器域名和端口";
  }catch(Exception ex){return "请检查服务器域名和端口";}
  return code.matches("[a-f0-9]{24}")?"":"请输入 24 位配对码";
 }
 static String denied(String path){
  return "/pair".equals(path)?"配对码不正确或已过期，请重新生成":"授权失效，请重新配对";
 }
 static String reply(String state,String answer){
  if("failed".equals(state)&&answer.startsWith("处理失败，未自动重试。")){
   if(answer.endsWith("HTTPError"))return "服务请求失败，请检查模型配置或稍后重试。";
   if(answer.endsWith("JSONDecodeError"))return "模型返回格式异常，请稍后重试或切换模型。";
   return "处理失败，请核对任务记录后再试。";
  }
  if(!answer.isEmpty())return answer;
  switch(state){
   case "queued":return "等待处理…";
   case "working":return "正在思考…";
   case "cancelled":return "已取消";
   case "paused":return "已暂停";
   case "held":return "已暂缓";
   case "waiting_node":return "等待设备连接";
   case "failed":return "处理失败";
   case "interrupted":return "任务已中断";
   case "needs_review":return "等待复核";
   case "completed":return "已完成";
   default:return "暂无回复";
  }
 }
}
