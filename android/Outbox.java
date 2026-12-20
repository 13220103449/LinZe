package cn.linze.pilot;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** One unacknowledged delivery per pairing, shared by Main and Call in one process. */
final class Outbox {
    static final class Pending extends IOException { private static final long serialVersionUID = 1L; }
    final File file;
    private final byte[] scope;
    private final SecretKey key;

    Outbox(File dir, String host, String token, SecretKey key) throws Exception {
        this.key = key;
        scope = MessageDigest.getInstance("SHA-256").digest(
            ("linze-send-v1\n" + host + "\n" + token).getBytes(StandardCharsets.UTF_8));
        file = new File(dir, "pending-" + UUID.nameUUIDFromBytes(scope));
    }

    private Cipher cipher(int mode, byte[] iv) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        if (iv == null) c.init(mode, key);
        else c.init(mode, key, new GCMParameterSpec(128, iv));
        c.updateAAD(scope);
        return c;
    }

    void stage(String event, String text, String files) throws Exception {
        stage(event,text,files,"");
    }

    void stage(String event, String text, String files, String chat) throws Exception {
        UUID.fromString(event);
        if (!chat.isEmpty()) {
            if (!chat.matches("[a-f0-9]{32}")) throw new IOException();
            event += "@" + chat;
        }
        synchronized (Outbox.class) {
            if (file.exists()) throw new Pending();
            Cipher c = cipher(Cipher.ENCRYPT_MODE, null);
            byte[] plain = (event + "\n" + files + "\n" + text).getBytes(StandardCharsets.UTF_8);
            if (files.contains("\n") || c.getIV().length != 12) throw new IOException();
            File tmp = new File(file.getPath() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(tmp)) {
                out.write(c.getIV());
                out.write(c.doFinal(plain));
                out.getFD().sync();
            }
            Files.move(tmp.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE);
        }
    }

    String[] read() throws Exception {
        synchronized (Outbox.class) {
            if (!file.exists()) return null;
            try (DataInputStream in = new DataInputStream(new FileInputStream(file))) {
                byte[] iv = new byte[12];
                in.readFully(iv);
                byte[] data = new byte[(int)file.length() - iv.length];
                in.readFully(data);
                String[] fields = new String(cipher(Cipher.DECRYPT_MODE, iv).doFinal(data),
                                             StandardCharsets.UTF_8).split("\n", 3);
                if (fields.length != 3) throw new IOException();
                String[] route = fields[0].split("@", -1);
                UUID.fromString(route[0]);
                if (route.length > 1) {
                    if (route.length != 2 || !route[1].matches("[a-f0-9]{32}")) throw new IOException();
                    return new String[]{route[0],fields[1],fields[2],route[1]};
                }
                return fields;
            }
        }
    }

    void quarantine() throws Exception {
        synchronized (Outbox.class) {
            try {
                read();
                return; // Never quarantine a healthy replacement.
            } catch (javax.crypto.AEADBadTagException | EOFException damaged) {
                Files.move(file.toPath(), new File(file.getPath()+"."+UUID.randomUUID()+".damaged").toPath(),
                           StandardCopyOption.ATOMIC_MOVE);
            }
        }
    }

    void clear(String event) throws Exception {
        synchronized (Outbox.class) {
            String[] pending = read();
            if (pending != null && pending[0].equals(event)) Files.delete(file.toPath());
        }
    }
}
