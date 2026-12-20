package cn.linze.pilot;

public class FeedbackTest {
 static void expect(String actual,String expected){
  if(!actual.equals(expected))throw new AssertionError(actual);
 }
 public static void main(String[] args){
  String code="0123456789abcdef01234567";
  for(String bad:new String[]{"http://example.org","example.org"})
   expect(Feedback.validate(bad,code),"地址需以 https:// 开头");
  expect(Feedback.validate("https://example.org/path",code),"请检查服务器域名和端口");
  expect(Feedback.validate("https://example.org","xyz"),"请输入 24 位配对码");
  expect(Feedback.validate("https://example.org/",code),"");
  expect(Feedback.denied("/pair"),"配对码不正确或已过期，请重新生成");
  expect(Feedback.denied("/history"),"授权失效，请重新配对");
  expect(Feedback.reply("cancelled",""),"已取消");
  expect(Feedback.reply("paused",""),"已暂停");
  expect(Feedback.reply("failed","处理失败，未自动重试。HTTPError"),"服务请求失败，请检查模型配置或稍后重试。");
  expect(Feedback.reply("completed","HTTPError"),"HTTPError");
 }
}
