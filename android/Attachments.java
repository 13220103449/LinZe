package cn.linze.pilot;

import android.content.*;
import android.graphics.*;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.util.Base64;
import java.io.*;
import java.util.*;
import org.json.*;

final class Attachments {
 static final int M=1024*1024;
 static String encode(byte[] b){return Base64.encodeToString(b,Base64.NO_WRAP);}
 static byte[] read(ContentResolver r,Uri uri)throws Exception{
  try(InputStream in=r.openInputStream(uri);ByteArrayOutputStream out=new ByteArrayOutputStream()){
   byte[] buf=new byte[16384];int n;
   while((n=in.read(buf))!=-1){
    if(out.size()+n>8*M)throw new IOException("单个文件不能超过 8 MB");
    out.write(buf,0,n);
   }
   return out.toByteArray();
  }
 }
 static void image(JSONArray a,String name,Bitmap bmp)throws Exception{
  if(bmp==null)throw new IOException("图片无法解码");
  try{
   ByteArrayOutputStream out=new ByteArrayOutputStream();
   for(int quality:new int[]{88,73,56}){
    out.reset();
    if(!bmp.compress(Bitmap.CompressFormat.JPEG,quality,out))throw new IOException();
    if(out.size()<=1500000)break;
   }
   if(out.size()>1500000)throw new IOException("图片过大，请裁剪后发送");
   a.put(new JSONObject().put("name",name+".jpg").put("data",encode(out.toByteArray())));
  }finally{bmp.recycle();}
 }
 static JSONArray load(ContentResolver r,Uri uri,int left)throws Exception{
  if(!"content".equals(uri.getScheme()))throw new IOException();
  String name="图片";
  try(android.database.Cursor c=r.query(uri,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null)){
   if(c!=null&&c.moveToFirst()&&!c.isNull(0))name=c.getString(0);
  }
  name=name.replaceAll("[\\p{Cntrl}/\\\\]","_");
  if(name.length()>135)throw new IOException("文件名过长");
  String lower=name.toLowerCase(Locale.ROOT);
  JSONArray a=new JSONArray();
  if(lower.endsWith(".pdf")){
   try(ParcelFileDescriptor fd=r.openFileDescriptor(uri,"r");PdfRenderer pdf=new PdfRenderer(fd)){
    if(pdf.getPageCount()>left)throw new IOException("最多 8 页，请拆分 PDF 后选择");
    for(int i=0;i<pdf.getPageCount();i++)try(PdfRenderer.Page p=pdf.openPage(i)){
     float scale=1800f/Math.max(p.getWidth(),p.getHeight());
     Bitmap bmp=Bitmap.createBitmap(Math.max(1,(int)(scale*p.getWidth())),Math.max(1,(int)(scale*p.getHeight())),Bitmap.Config.ARGB_8888);
     bmp.eraseColor(Color.WHITE);p.render(bmp,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
     image(a,name+" 第"+(i+1)+"页",bmp);
    }
   }
  }else if(String.valueOf(r.getType(uri)).startsWith("image/")||lower.matches(".*[.](png|jpe?g|webp|heic)")){
   if(android.os.Build.VERSION.SDK_INT>=28)modern(r,uri,a,name);
   else{
    byte[] bytes=read(r,uri);
    BitmapFactory.Options opts=new BitmapFactory.Options();opts.inJustDecodeBounds=true;
    BitmapFactory.decodeByteArray(bytes,0,bytes.length,opts);opts.inJustDecodeBounds=false;opts.inSampleSize=1;
    while(Math.max(opts.outWidth,opts.outHeight)/opts.inSampleSize>2048)opts.inSampleSize*=2;
    image(a,name,BitmapFactory.decodeByteArray(bytes,0,bytes.length,opts));
   }
  }else{
   if(!lower.matches(".*[.](txt|csv|md|tsv|json|docx|xlsx|pptx)"))throw new IOException("支持图片、PDF、Word、Excel、PPT、新版 Office 格式和文本表格");
   a.put(new JSONObject().put("name",name).put("data",encode(read(r,uri))));
  }
  return a;
 }
 @android.annotation.TargetApi(28)
 static void modern(ContentResolver r,Uri uri,JSONArray a,String name)throws Exception{
  Bitmap b=ImageDecoder.decodeBitmap(ImageDecoder.createSource(r,uri),(decoder,info,src)->{
   decoder.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
   int w=info.getSize().getWidth(),h=info.getSize().getHeight();
   double scale=Math.min(1,2048.0/Math.max(w,h));
   decoder.setTargetSize(Math.max(1,(int)(w*scale)),Math.max(1,(int)(h*scale)));
  });
  image(a,name,b);
 }
}
