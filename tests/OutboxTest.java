package cn.linze.pilot;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.UUID;
import javax.crypto.spec.SecretKeySpec;

public class OutboxTest {
    public static void main(String[] args) throws Exception {
        File dir = new File(args[0]);
        SecretKeySpec key = new SecretKeySpec(new byte[32], "AES");
        Outbox box = new Outbox(dir, "test.invalid", "pair", key);
        String event = args[1];
        String files = args[2];
        String text = "整理讲稿\n📎 第二行";
        if ("stage".equals(args[3])) {
            box.stage(event, text, files);
            Runtime.getRuntime().halt(0);
        }
        if (!Arrays.equals(box.read(), new String[]{event, files, text})) throw new AssertionError();
        if (new Outbox(dir, "test.invalid", "other", key).read() != null) throw new AssertionError();
        String other = UUID.randomUUID().toString();
        try {
            box.stage(other, text, files);
            throw new AssertionError();
        } catch (Outbox.Pending expected) {}
        box.clear(other);
        byte[] raw = Files.readAllBytes(box.file.toPath());
        if (new String(raw, StandardCharsets.UTF_8).contains(text)) throw new AssertionError();
        raw[raw.length-1] ^= 1;
        Files.write(box.file.toPath(), raw);
        try {
            box.read();
            throw new AssertionError();
        } catch (javax.crypto.AEADBadTagException expected) {}
        raw[raw.length-1] ^= 1;
        Files.write(box.file.toPath(), raw);
        box.quarantine();
        if (box.read() == null) throw new AssertionError();
        raw[raw.length-1] ^= 1;
        Files.write(box.file.toPath(), raw);
        box.quarantine();
        if (box.read() != null) throw new AssertionError();
        String chat = UUID.randomUUID().toString().replace("-","");
        box.stage(event,text,files,chat);
        if (!Arrays.equals(new Outbox(dir,"test.invalid","pair",key).read(),
                           new String[]{event,files,text,chat})) throw new AssertionError();
        box.clear(event);
        if (box.read() != null) throw new AssertionError();
    }
}
