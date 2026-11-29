package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.util.ArrayList;
import java.util.List;

import javax.xml.parsers.DocumentBuilderFactory;

import org.junit.Test;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

// Android Auto finds Crate through the manifest: the exported library
// service with both browse actions and the automotive media descriptor.
public class AndroidAutoManifestTest {
    private static final String ANDROID = "http://schemas.android.com/apk/res/android";

    private static File source(String path) {
        File module = new File("src/main/" + path);
        return module.exists() ? module : new File("app/src/main/" + path);
    }

    private static Document parse(String path) throws Exception {
        DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        return factory.newDocumentBuilder().parse(source(path));
    }

    private static Element service(Document manifest, String name) {
        NodeList services = manifest.getElementsByTagName("service");
        for (int index = 0; index < services.getLength(); index++) {
            Element service = (Element) services.item(index);
            if (name.equals(service.getAttributeNS(ANDROID, "name"))) return service;
        }
        throw new AssertionError("No service " + name);
    }

    private static List<String> names(Element parent, String tag) {
        List<String> names = new ArrayList<>();
        NodeList nodes = parent.getElementsByTagName(tag);
        for (int index = 0; index < nodes.getLength(); index++) {
            names.add(((Element) nodes.item(index)).getAttributeNS(ANDROID, "name"));
        }
        return names;
    }

    @Test
    public void exportsTheLibraryServiceForMediaBrowsers() throws Exception {
        Element service = service(parse("AndroidManifest.xml"), ".CrateNativePlaybackService");

        assertEquals("true", service.getAttributeNS(ANDROID, "exported"));
        assertEquals("mediaPlayback", service.getAttributeNS(ANDROID, "foregroundServiceType"));
        List<String> actions = names(service, "action");
        assertTrue(actions.contains("androidx.media3.session.MediaLibraryService"));
        assertTrue(actions.contains("androidx.media3.session.MediaSessionService"));
        assertTrue(actions.contains("android.media.browse.MediaBrowserService"));
    }

    @Test
    public void exportsTheReadOnlyArtworkProviderPerBuild() throws Exception {
        NodeList providers = parse("AndroidManifest.xml").getElementsByTagName("provider");
        Element artwork = null;
        for (int index = 0; index < providers.getLength(); index++) {
            Element provider = (Element) providers.item(index);
            if (".CrateArtworkProvider".equals(provider.getAttributeNS(ANDROID, "name"))) artwork = provider;
        }
        if (artwork == null) throw new AssertionError("No artwork provider");
        // Car hosts open icon URIs without a grant; debug and release builds
        // each get their own authority.
        assertEquals("true", artwork.getAttributeNS(ANDROID, "exported"));
        assertEquals("${applicationId}.artwork", artwork.getAttributeNS(ANDROID, "authorities"));
        assertEquals("", artwork.getAttributeNS(ANDROID, "writePermission"));
    }

    @Test
    public void declaresTheAutomotiveMediaDescriptor() throws Exception {
        Document manifest = parse("AndroidManifest.xml");
        NodeList metadata = manifest.getElementsByTagName("meta-data");
        String descriptor = null;
        String icon = null;
        for (int index = 0; index < metadata.getLength(); index++) {
            Element entry = (Element) metadata.item(index);
            String name = entry.getAttributeNS(ANDROID, "name");
            if ("com.google.android.gms.car.application".equals(name)) {
                descriptor = entry.getAttributeNS(ANDROID, "resource");
            }
            if ("com.google.android.gms.car.notification.SmallIcon".equals(name)) {
                icon = entry.getAttributeNS(ANDROID, "resource");
            }
        }
        assertEquals("@xml/automotive_app_desc", descriptor);
        assertEquals("@drawable/ic_stat_crate", icon);

        Document automotive = parse("res/xml/automotive_app_desc.xml");
        NodeList uses = automotive.getElementsByTagName("uses");
        assertEquals(1, uses.getLength());
        assertEquals("media", ((Element) uses.item(0)).getAttribute("name"));
    }
}
