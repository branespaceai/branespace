using System;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Threading;
namespace BranespaceTest {
// Disposable loopback TLS server for the real bootstrap downloader. It serves
// only the four selected fixture files and never prints request credentials.
public sealed class ReleaseServer : IDisposable {
    readonly TcpListener listener;
    readonly Thread thread;
    readonly X509Certificate2 certificate;
    readonly string root;
    volatile bool stopped;
    public volatile string Mode="normal";
    public string Prefix="/release/";
    public bool Nested;
    public volatile bool CredentialsReceived;
    public int Requests;
    public int Port {get;private set;}
    public ReleaseServer(X509Certificate2 cert,string directory) {
        certificate=cert;root=directory;
        listener=new TcpListener(IPAddress.Loopback,0);listener.Start();
        Port=((IPEndPoint)listener.LocalEndpoint).Port;
        thread=new Thread(Run);thread.IsBackground=true;thread.Start();
    }
    void Run() {
        while(!stopped) {
            try {using(TcpClient client=listener.AcceptTcpClient()) Serve(client);}
            catch (Exception) {if(stopped) return;}
        }
    }
    void Serve(TcpClient client) {
        client.ReceiveTimeout=10000;client.SendTimeout=10000;
        using(SslStream stream=new SslStream(client.GetStream(),false)) {
            stream.AuthenticateAsServer(certificate,false,SslProtocols.Tls12,false);
            var reader=new StreamReader(stream,Encoding.ASCII,false,1024,true);
            string line=reader.ReadLine();
            if(line==null || line.Length>2048) return;
            string[] request=line.Split(' ');
            if(request.Length!=3 || request[0]!="GET" || !request[1].StartsWith(Prefix,StringComparison.Ordinal)) return;
            for(int i=0;i<64;++i) {
                line=reader.ReadLine();
                if(line==null || line.Length>8192) return;
                if(line.Length==0) break;
                if(line.StartsWith("Authorization:",StringComparison.OrdinalIgnoreCase) ||
                    line.StartsWith("Cookie:",StringComparison.OrdinalIgnoreCase)) CredentialsReceived=true;
                if(i==63) return;
            }
            string name=request[1].Substring(Prefix.Length);
            if(Nested) {
                if(!System.Text.RegularExpressions.Regex.IsMatch(name,
                    @"\A[0-9a-z.]+/x86_64/[1-9][0-9]{0,3}/chocolatey/(?:payload\.(?:json|cat)|BranespaceInstaller\.exe|application\.zip|branespace\.[0-9a-z.-]+\.nupkg)\z")) return;
            } else if(name!="payload.json" && name!="payload.cat" && name!="BranespaceInstaller.exe" && name!="application.zip") return;
            Interlocked.Increment(ref Requests);
            string mode=Mode;
            if(mode=="redirect") {
                byte[] redirect=Encoding.ASCII.GetBytes("HTTP/1.1 302 Found\r\nLocation: https://localhost:"+Port+"/unexpected\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                stream.Write(redirect,0,redirect.Length);stream.Flush();return;
            }
            using(FileStream file=File.OpenRead(Path.Combine(root,name))) {
                byte[] header=Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: "+file.Length+"\r\nConnection: close\r\n\r\n");
                stream.Write(header,0,header.Length);
                if(mode=="truncate" && name.EndsWith("application.zip",StringComparison.Ordinal)) {
                    byte[] partial=new byte[64];int count=file.Read(partial,0,partial.Length);
                    stream.Write(partial,0,count);
                } else file.CopyTo(stream,65536);
                stream.Flush();
            }
        }
    }
    public void Dispose() {
        stopped=true;listener.Stop();
        if(!thread.Join(12000)) throw new IOException("Fixture TLS server did not settle.");
    }
}
}
