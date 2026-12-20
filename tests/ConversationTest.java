package cn.linze.pilot;
public class ConversationTest {
 static void check(boolean test){if(!test)throw new AssertionError();}
 public static void main(String[] args){
  for(int type:new int[]{3,4,7,8,22,26})check(Conversation.headset(type));
  check(!Conversation.headset(2)); // speaker
  check(Conversation.canUseAudio(0,true));
  check(!Conversation.canUseAudio(0,false));
  for(int mode:new int[]{1,2,3,4})check(!Conversation.canUseAudio(mode,true));
  Conversation c=new Conversation();
  check(c.interpret("交给团队，准备周报。",1).startsWith("提示 "));
  check(c.interpret("确认派单。",25000).equals("任务 准备周报"));
  check(c.interpret("确认派单",26000).startsWith("提示 "));
  c.interpret("帮我派单：联系客户",27000);
  check(c.interpret("取消",30000).startsWith("提示 "));
  check(c.interpret("确认派单",30500).startsWith("提示 "));
  c.interpret("交给团队 写周报",36000);
  check(c.interpret("确认派单",97000).contains("超时"));
  check(c.interpret("设备 自动 保存草稿 x",100000).startsWith("语音聊天 "));
  check(c.interpret("任务 发送邮件",100000).startsWith("语音聊天 "));
  check(Conversation.end("挂断。")&&!Conversation.end("先别挂断"));
  check(c.interpret("查看团队进度。",100000).equals("团队进度"));
  Conversation.Delivery a=new Conversation.Delivery("任务 起草邮件");
  check(a.background()&&!a.event.equals(new Conversation.Delivery(a.text).event));
  System.out.println("Voice intent checks OK");
 }
}
