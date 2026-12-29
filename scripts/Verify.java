import com.android.apksig.ApkVerifier;
import java.io.File;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import java.util.TreeSet;

public class Verify {
    private static String fingerprint(X509Certificate cert) throws Exception {
        return HexFormat.of().formatHex(
            MessageDigest.getInstance("SHA-256").digest(cert.getEncoded()));
    }

    public static void main(String[] args) throws Exception {
        var result = new ApkVerifier.Builder(new File(args[0])).build().verify();
        if (!result.isVerified() || result.getSignerCertificates().isEmpty()) {
            throw new SecurityException("APK verification failed: " + result.getErrors());
        }
        var signers = new TreeSet<String>();
        for (var cert : result.getSignerCertificates()) signers.add(fingerprint(cert));
        for (var signer : result.getV3SchemeSigners()) signers.add(fingerprint(signer.getCertificate()));
        for (var signer : result.getV31SchemeSigners()) signers.add(fingerprint(signer.getCertificate()));
        signers.forEach(System.out::println);
    }
}
