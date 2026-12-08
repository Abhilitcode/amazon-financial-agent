# AWS EC2 Deployment Guide

A step-by-step record of how this project was deployed to an AWS EC2 Ubuntu server and made publicly accessible over HTTPS.

This guide is written in simple English. It explains not only **what command to run**, but also **why we run it** and how each part fits into the deployment.

> **Deployed application:** https://smart-finance-hub.duckdns.org  
> **GitHub repository:** https://github.com/Abhilitcode/amazon-financial-agent  
> **Cloud provider / region:** AWS EC2, Asia Pacific (Mumbai) `ap-south-1`  
> **Server OS:** Ubuntu Server 24.04 LTS  
> **Web interface:** Streamlit  
> **Separate API service:** FastAPI  
> **Container tools:** Docker and Docker Compose  
> **Web server / reverse proxy:** Nginx  
> **Domain:** DuckDNS  
> **HTTPS certificate:** Let's Encrypt, installed using Certbot

---

## 1. Understand the deployment architecture first

The application has two services:

- **Streamlit** provides the user interface and runs on port `8501`.
- **FastAPI** is a separate REST API service and runs on port `8000`.

Both services are run in Docker containers. Nginx is installed directly on the Ubuntu EC2 server, outside Docker.

The deployed request flow looks like this:

```text
                Friend / Public user
                         |
                         | HTTPS
                         v
       https://smart-finance-hub.duckdns.org
                         |
                         v
                  AWS EC2 server
                         |
                         v
                       Nginx
                  (port 80 / 443)
                         |
              +----------+----------+
              |                     |
        Normal web request       /api/ request
              |                     |
              v                     v
       127.0.0.1:8501        127.0.0.1:8000
              |                     |
              v                     v
       Streamlit container    FastAPI container
```

### What is Nginx? Think of a receptionist.

Imagine an office building with two departments:

- The Streamlit department is on one floor.
- The FastAPI department is on another floor.
- Visitors enter through the main reception.

Nginx is like the **receptionist at the entrance**.

A visitor does not need to know which internal room or department handles their request. They visit one public address. The receptionist checks where the visitor wants to go and directs them to the correct department.

In our deployment:

- A normal request, such as opening the website, is sent by Nginx to Streamlit on port `8501`.
- A request beginning with `/api/` is sent to FastAPI on port `8000`.

Nginx also handles the public-facing web connection, including HTTPS. The Docker services do not need to be directly exposed to the internet.

### Why use a reverse proxy?

Without Nginx, a user might need to visit an address such as:

`http://SERVER_PUBLIC_IP:8501`

With Nginx, users can visit a clean domain without specifying the application port:

`https://smart-finance-hub.duckdns.org`

Nginx receives the request on the standard web ports and forwards it internally.

### Important detail about this project's API

The Streamlit application currently uses the MCP financial tools directly. FastAPI is a separate REST entry point that uses the same agent logic. **Streamlit is not currently configured to call FastAPI as its backend.**

Nginx routes `/api/` requests to FastAPI so that the API can also be reached through the public domain.

---

## 2. Create the EC2 instance in AWS

An EC2 instance is a virtual computer rented from AWS. We use it as the server that stays online and runs our application.

The instance used for this deployment had these settings:

| Setting | Value |
|---|---|
| Instance name | `financial-ai-agent` |
| Region | Asia Pacific (Mumbai), `ap-south-1` |
| Operating system | Ubuntu Server 24.04 LTS |
| Instance type | `t3.small` |
| CPU | 2 vCPUs |
| Memory | 2 GiB |
| Storage | 20 GiB gp3 |
| Key pair | `financial-ai-key` |
| Key file on Windows | `D:\\financial-ai-key.pem` |

### What is a key pair?

AWS creates a key pair so that we can securely connect to the server using SSH.

- The private key is the `.pem` file downloaded to the computer.
- The public key is placed on the EC2 server.
- SSH uses the private key to prove that we are allowed to log in.

**Keep the private `.pem` file secret. Never upload it to GitHub or share it.**

### Configure the EC2 security group

A security group acts like a firewall for the EC2 instance. It decides which incoming network connections are allowed.

The inbound rules used for this deployment were:

| Type | Port | Source | Why it is needed |
|---|---:|---|---|
| SSH | 22 | My public IP only (`/32`) | Secure server administration |
| HTTP | 80 | `0.0.0.0/0` | Public web traffic and certificate validation / HTTP redirect |
| HTTPS | 443 | `0.0.0.0/0` | Secure public application access |

We did **not** open ports `8501` and `8000` to the public internet. Nginx reaches those services internally through the EC2 server's loopback address.

### Why restrict SSH to one IP?

Port 22 is used to administer the server. Allowing SSH from every IP would expose the login service to the entire internet. Restricting it to the administrator's current public IP reduces unnecessary exposure.

If the administrator's internet IP changes, the SSH rule may need to be updated in the AWS security group.

---

## 3. Connect to EC2 from Windows using SSH

Open PowerShell on the Windows computer.

The SSH command used was:

```powershell
ssh -i "D:\financial-ai-key.pem" ubuntu@3.108.254.118
```

What each part means:

- `ssh`: Starts a secure remote terminal connection.
- `-i`: Tells SSH which identity/private-key file to use.
- `"D:\financial-ai-key.pem"`: Location of the downloaded private key.
- `ubuntu`: Default login username for this Ubuntu EC2 image.
- `3.108.254.118`: EC2 instance's public IPv4 address at deployment time.

After a successful connection, the terminal prompt looked similar to:

```text
ubuntu@ip-172-31-0-206:~$
```

The prompt shows that commands are now running on the remote Ubuntu server, not on the Windows computer.

### Error encountered: SSH could not read the PEM file

Initially, SSH reported a permission error similar to:

```text
Load key "...financial-ai-key.pem": Permission denied
```

The problem was the Windows file permissions on the private key. SSH must be able to read the key securely.

We fixed it through the Windows interface:

1. Right-click `financial-ai-key.pem`.
2. Select **Properties**.
3. Open the **Security** tab.
4. Select **Advanced**.
5. Disable inheritance and choose the option to convert inherited permissions into explicit permissions.
6. Ensure the current Windows login account has **Read** permission.
7. Keep the required SYSTEM and Administrators permissions.
8. Apply the changes and retry the SSH command.

After correcting the file permissions, the SSH connection worked.

> The exact Windows account and permission layout can differ between computers. The important point is that the private key must not be readable by unrelated users.

---

## 4. Update Ubuntu and install the required tools

Once connected through SSH, update the server's package information:

```bash
sudo apt update
```

**Why?** Ubuntu maintains a list of available software packages. This command refreshes that list so that package installation uses current package information.

Install Docker:

```bash
sudo apt install -y docker.io
```

- `sudo` runs the command with administrator privileges.
- `apt install` installs a software package.
- `-y` automatically answers yes to the installation confirmation.
- `docker.io` is the Ubuntu package that installs Docker Engine.

Check the installation:

```bash
docker --version
```

Install the Docker Compose v2 plugin:

```bash
sudo apt install -y docker-compose-v2
```

Check it:

```bash
docker compose version
```

Notice that the command is `docker compose` with a space. This is the modern Compose v2 command.

Install Git:

```bash
sudo apt install -y git
```

Check it:

```bash
git --version
```

Git is used to download the project repository and its source code from GitHub.

### Allow the Ubuntu user to run Docker

By default, Docker commands may require administrator privileges. We added the current Ubuntu user to the Docker group:

```bash
sudo usermod -aG docker $USER
```

- `usermod` modifies a user account.
- `-aG docker` adds the user to the Docker group without removing existing group memberships.
- `$USER` means the currently logged-in Ubuntu username.

**Important:** Group membership changes take effect in a new login session. We exited SSH and connected again, then checked:

```bash
docker ps
```

If this command works without `sudo`, the user can access Docker through the group.

The `docker ps` command lists running containers. It is also a useful quick check after deployment.

> Membership in the Docker group grants powerful control over the host. Only trusted server administrators should be members of this group.

---

## 5. Download the project from GitHub

Clone the repository:

```bash
git clone https://github.com/Abhilitcode/amazon-financial-agent.git
```

What it does:

- `git clone` downloads the repository and its Git history.
- The URL identifies the GitHub repository.

Move into the project directory:

```bash
cd amazon-financial-agent
```

The `cd` command means “change directory.” Commands from this point should be run from the project directory unless stated otherwise.

Check the files:

```bash
ls -la
```

The `ls` command lists files. The `-la` options also show hidden files and detailed information.

---

## 6. Create the environment file securely

The application needs its API key and other environment settings. These are kept in a local `.env` file.

Create or edit the file:

```bash
nano .env
```

- `nano` opens a simple terminal text editor.
- `.env` is the environment configuration file used by Docker Compose.

Add the required environment variables using the names expected by the application. For example:

```env
OPENAI_API_KEY=your_api_key_here
```

The example above is a placeholder, not a real key. Use the actual required values privately on the server.

In Nano:

1. Type or paste the environment variable lines.
2. Press `Ctrl + O` to save.
3. Press Enter to confirm the filename.
4. Press `Ctrl + X` to exit.

Check that the file exists without displaying its contents:

```bash
ls -la .env
```

### Why is the .env file important?

The application needs credentials to communicate with external services. Environment variables provide those values to the containers at runtime.

The Compose file includes:

```yaml
env_file:
  - .env
```

This tells Docker Compose to load variables from the root `.env` file into the relevant service containers.

**Security rules:**

- Never paste API keys into public documentation, screenshots, or chat messages.
- Never commit `.env` to GitHub.
- Keep the `.env` file out of the Docker build context as well.
- Use placeholders in examples and guides, never real credentials.
- Check that `.env` is ignored by Git before committing changes.

---

## 7. Understand Docker and Docker Compose for this project

Docker packages an application and its dependencies into a container. A container gives the application a consistent runtime environment.

Docker Compose lets us define and run multiple related containers using one YAML configuration file.

This project has two Compose services:

| Compose service | Container name | Internal application port |
|---|---|---:|
| `streamlit` | `financial-agent-streamlit` | 8501 |
| `api` | `financial-agent-api` | 8000 |

The project uses the same Docker build context for both services, but each service starts a different application command.

The Streamlit service starts with:

```bash
streamlit run app.py --server.address=0.0.0.0 --server.port=8501
```

The FastAPI service starts with:

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

Inside a container, `0.0.0.0` means the application listens on all network interfaces in that container. It does **not** mean that we must expose the port publicly on the internet. The host-side port mapping controls that.

### Important deployment security change: bind published ports to localhost

The original Compose configuration published the application ports like this:

```yaml
ports:
  - "8501:8501"
```

and:

```yaml
ports:
  - "8000:8000"
```

A mapping in this form normally publishes the port on the host's network interfaces. We changed the deployment configuration on the EC2 server to bind each published port only to the loopback address:

```yaml
services:
  streamlit:
    build: .
    container_name: financial-agent-streamlit
    ports:
      - "127.0.0.1:8501:8501"
    env_file:
      - .env
    command: streamlit run app.py --server.address=0.0.0.0 --server.port=8501

  api:
    build: .
    container_name: financial-agent-api
    ports:
      - "127.0.0.1:8000:8000"
    env_file:
      - .env
    command: uvicorn api.main:app --host 0.0.0.0 --port 8000
```

The important difference is the `127.0.0.1:` at the beginning of each port mapping.

- `127.0.0.1` is the loopback address. It means “this same server.”
- Nginx running on the EC2 host can connect to these ports.
- Direct connections to these published ports from the public internet are not accepted through the host's external interfaces.

This creates the intended path:

`Public user → Nginx → localhost port → Docker container`

Nginx is the public entry point; the application ports stay private to the EC2 host.

> The EC2 deployment used this loopback-only configuration. If the repository's Compose file does not contain these mappings, apply the change on the server before starting the deployment. Do not assume the EC2-only configuration has automatically been committed to GitHub.

### Validate the Compose configuration

Run:

```bash
docker compose config --quiet
```

This asks Docker Compose to read and validate the YAML and its configuration. The `--quiet` option suppresses the expanded configuration when no error is found.

If the command returns without an error, continue.

### Build the Docker images

```bash
docker compose build
```

This reads the Dockerfile and builds the images needed by the services. The first build can take time because dependencies and application files must be prepared.

### Start the containers in the background

```bash
docker compose up -d
```

- `up` creates and starts the services.
- `-d` means detached mode, so the containers continue running in the background and the terminal returns to the prompt.

### Check that the containers are running

```bash
docker ps
```

The two expected container names are:

- `financial-agent-streamlit`
- `financial-agent-api`

### Check application logs

```bash
docker compose logs
```

To follow logs live:

```bash
docker compose logs -f
```

Press `Ctrl + C` to stop following the logs. This does not stop the containers.

### Test Streamlit locally on the EC2 server

```bash
curl http://localhost:8501
```

`curl` sends an HTTP request from the server. Streamlit should return HTML for the application page.

---

## 8. Install and configure Nginx

Install Nginx:

```bash
sudo apt install -y nginx
```

Check whether it is running:

```bash
sudo systemctl status nginx
```

The expected status is `active (running)`.

### What is systemctl?

`systemctl` is used to inspect and manage services on Ubuntu.

Examples:

- `status` checks a service.
- `start` starts a service.
- `stop` stops a service.
- `restart` restarts a service.
- `reload` asks a service to reload its configuration.

### Create the Nginx site configuration

Open a new configuration file:

```bash
sudo nano /etc/nginx/sites-available/financial-agent
```

Add this configuration:

```nginx
server {
    listen 80;
    server_name smart-finance-hub.duckdns.org;

    location / {
        proxy_pass http://127.0.0.1:8501;

        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_read_timeout 86400;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000/;

        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Save with `Ctrl + O`, Enter, and `Ctrl + X`.

### Understand the important Nginx lines

**`listen 80;`**

Nginx listens for normal HTTP requests on port 80. Certbot later configures HTTPS on port 443.

**`server_name smart-finance-hub.duckdns.org;`**

This tells Nginx which domain this server block handles.

**`location /`**

This block handles normal website requests.

**`proxy_pass http://127.0.0.1:8501;`**

This forwards those requests to Streamlit, which is available locally on port 8501.

**`proxy_http_version 1.1;` and the Upgrade / Connection headers**

These support the WebSocket connection used by Streamlit for interactive communication. A reverse proxy must handle this correctly so that interactive updates continue working.

**`proxy_set_header` lines**

These pass useful information about the original request to the application, such as the requested host, client IP, and original protocol.

**`proxy_read_timeout 86400;`**

This gives the upstream connection a long read timeout (86,400 seconds, or 24 hours). It helps avoid prematurely closing long-lived interactive connections.

### Understand the API route

The API block is:

```nginx
location /api/ {
    proxy_pass http://127.0.0.1:8000/;
}
```

The trailing slash after port `8000` is important. With this location and proxy URL, Nginx replaces the matched `/api/` prefix with `/` when forwarding the request.

For example:

- Public request: `https://smart-finance-hub.duckdns.org/api/health`
- FastAPI receives: `/health`

This allows the API to be reached through the same public domain while the FastAPI service itself remains bound to localhost.

### Enable the site

Nginx keeps available site configurations in `sites-available`. A symbolic link in `sites-enabled` activates a site.

Run:

```bash
sudo ln -s /etc/nginx/sites-available/financial-agent /etc/nginx/sites-enabled/
```

Remove the default site link so it does not conflict with the intended site:

```bash
sudo rm /etc/nginx/sites-enabled/default
```

### Check Nginx configuration syntax

```bash
sudo nginx -t
```

This checks the configuration for syntax errors. It does not restart Nginx.

If the test succeeds, reload Nginx:

```bash
sudo systemctl reload nginx
```

A reload applies the new configuration without unnecessarily stopping the service.

### Test Nginx on the server

```bash
curl http://localhost
```

This sends a request to Nginx on the EC2 server. Nginx should forward the request to Streamlit and return the application HTML.

At this stage, the public IP could also be opened in a browser:

`http://3.108.254.118`

The Streamlit application loaded through Nginx.

---

## 9. Connect a free domain using DuckDNS

An IP address works, but a domain name is easier to remember and share.

DuckDNS provides a free subdomain. We created:

`smart-finance-hub.duckdns.org`

The domain must point to the EC2 instance's **public IPv4 address**.

For this deployment, the public IP was:

`3.108.254.118`

The private IP was:

`172.31.0.206`

### Public IP versus private IP

- A **public IP** is used to reach the EC2 server over the internet.
- A **private IP** is used for communication inside the AWS network.

We entered the EC2 public IP in DuckDNS, not the private IP.

During setup, DuckDNS initially showed a different IP address (`103.77.80.170`). That was not the EC2 server's public IP. We replaced it with `3.108.254.118` and updated the domain.

### Verify that DNS points to EC2

Run this command on Ubuntu:

```bash
getent hosts smart-finance-hub.duckdns.org
```

It returned:

```text
3.108.254.118   smart-finance-hub.duckdns.org
```

This confirms that the server resolved the domain to the expected EC2 public IP.

### Important: public IP can change

This EC2 instance did not have an Elastic IP. A public IPv4 address can change after an instance stop/start cycle.

If the public IP changes:

1. Find the new public IPv4 address in the EC2 console.
2. Update the DuckDNS record to point to the new address.
3. Verify it again with `getent hosts smart-finance-hub.duckdns.org`.

If the DNS record points to an old address, the domain may stop reaching the instance.

---

## 10. Enable HTTPS for free using Let's Encrypt and Certbot

### Why HTTPS was necessary

Initially, the application was accessible over HTTP:

`http://3.108.254.118`

The browser showed **Not secure**. The microphone feature did not work because browsers generally require microphone access to run in a secure context.

A public HTTP website is not considered a secure context for microphone access. Localhost is a special browser exception, but a public EC2 IP over HTTP does not get that exception.

That is why the application needed public-facing HTTPS.

**Important distinction:** We needed HTTPS between the user's browser and Nginx. It was not necessary to configure HTTPS between Nginx and the local Streamlit container for this microphone requirement. The internal connection can remain HTTP over the EC2 host's loopback interface.

### What is Let's Encrypt?

Let's Encrypt is a certificate authority that provides free SSL/TLS certificates.

The certificate allows the browser to establish an encrypted HTTPS connection and verify that it is connecting to the domain covered by the certificate.

### What is Certbot?

Certbot is a tool that obtains and installs Let's Encrypt certificates. We used its Nginx plugin so it could update the Nginx configuration.

Install Certbot and the Nginx plugin:

```bash
sudo apt update
sudo apt install -y certbot python3-certbot-nginx
```

What the packages do:

- `certbot` obtains and manages the certificate.
- `python3-certbot-nginx` allows Certbot to work with Nginx automatically.

### Request the certificate

Run:

```bash
sudo certbot --nginx -d smart-finance-hub.duckdns.org
```

Explanation:

- `sudo` runs Certbot with administrator privileges.
- `certbot` starts the certificate process.
- `--nginx` asks Certbot to configure Nginx.
- `-d` specifies the domain name for the certificate.

Certbot asks for an email address, acceptance of the terms, and whether to redirect HTTP traffic to HTTPS.

The email address can be a regular personal email address. It does not have to be a DuckDNS email address. It is used for important certificate-related notifications.

When asked about HTTP-to-HTTPS redirection, choose the redirect option. This makes visitors who use the HTTP URL get redirected to the HTTPS URL.

After successful completion, the application is available at:

**https://smart-finance-hub.duckdns.org**

### Is the certificate paid?

No. The DuckDNS subdomain and Let's Encrypt certificate used here are free. Certbot is also free and open source.

Let's Encrypt certificates have a limited validity period, so renewal must be handled regularly. Certbot normally configures automatic renewal on supported Ubuntu installations.

Check the renewal configuration:

```bash
sudo certbot renew --dry-run
```

This performs a renewal test without replacing the currently active certificate. A successful dry run is a good sign that automatic renewal is configured correctly.

---

## 11. Verify the public application and microphone

Open this URL in a browser:

**https://smart-finance-hub.duckdns.org**

Check the following:

1. The application loads.
2. The browser reports that the connection is secure.
3. The microphone control is available.
4. Grant microphone permission when the browser asks.
5. Test voice input and confirm that transcription works.

In this deployment, the microphone worked after HTTPS was enabled.

The browser's microphone permission is separate from the application's own audio processing. HTTPS makes the browser API available, but the user must still grant permission and the app's transcription flow must work.

---

## 12. Useful commands for day-to-day maintenance

Run these commands from the project directory on EC2.

### Check running containers

```bash
docker ps
```

Shows currently running containers.

### Check all Compose services

```bash
docker compose ps
```

Shows the status of services defined in the Compose file.

### View logs

```bash
docker compose logs
```

Shows service logs.

Follow logs live:

```bash
docker compose logs -f
```

Use this when investigating application startup errors or runtime problems.

### Restart services

```bash
docker compose restart
```

Restarts the existing containers without rebuilding the images.

### Rebuild and start after code or dependency changes

```bash
docker compose up --build -d
```

Use this when application code, dependencies, or the Dockerfile has changed and a new image is needed.

### Pull the latest GitHub changes

```bash
git pull
```

Downloads changes from the tracked remote branch. Run this from the repository directory.

After pulling code changes, rebuild and restart the services if the changes affect the application image:

```bash
docker compose up --build -d
```

Be careful not to overwrite server-specific configuration changes, such as the loopback-only port mappings, when pulling updates. Review changes to `compose.yaml` before applying them.

### Stop and remove the Compose containers and network

```bash
docker compose down
```

This stops and removes the Compose containers and network. It does not delete the project source code or the `.env` file.

### Check Nginx

```bash
sudo systemctl status nginx
```

### Validate Nginx after editing its configuration

```bash
sudo nginx -t
```

Only reload after the syntax check succeeds:

```bash
sudo systemctl reload nginx
```

### Check domain resolution

```bash
getent hosts smart-finance-hub.duckdns.org
```

### Check certificate renewal

```bash
sudo certbot renew --dry-run
```

---

## 13. Problems encountered and how they were resolved

This section records the actual deployment issues and the solutions used.

| Problem | Why it happened | Resolution |
|---|---|---|
| SSH could not read the PEM key | Windows file permissions prevented SSH from reading the private key | Updated the key's Windows Security / Advanced Security permissions and allowed the current Windows account to read it |
| Docker commands required extra permissions | The Ubuntu user was not yet in the Docker group | Ran `sudo usermod -aG docker $USER`, then exited and reconnected SSH |
| Application ports were published on the host | The original Compose port mappings did not restrict the host-side binding to loopback | Changed the mappings to `127.0.0.1:8501:8501` and `127.0.0.1:8000:8000` |
| DuckDNS initially showed the wrong IP | The record showed the local internet connection's public IP rather than the EC2 public IP | Updated the DuckDNS record to the EC2 public IP, `3.108.254.118` |
| Browser microphone did not work on the public URL | The public application was being opened over HTTP, which is not a secure context for microphone access | Configured HTTPS using Let's Encrypt and Certbot |
| Browser displayed “Not secure” | The public URL was using HTTP before the certificate was installed | Obtained and installed the certificate, then enabled HTTP-to-HTTPS redirection |

### A useful lesson from the deployment

A service can work perfectly on the server and still fail for a public user because of networking, browser security, or reverse-proxy configuration.

It is important to test each layer separately:

1. Is the container running?
2. Does the application respond locally?
3. Can Nginx reach the local application port?
4. Does the domain resolve to the EC2 public IP?
5. Can the browser connect securely over HTTPS?
6. Do interactive features such as microphone access work?

---

## 14. Security points to remember

- Do not commit `.env`, API keys, private keys, or other secrets to GitHub.
- Do not expose ports `8501` and `8000` publicly when Nginx is intended to be the public entry point.
- Keep SSH restricted to trusted IP addresses.
- Use HTTPS for public access.
- Keep the operating system and packages updated.
- Check application and Nginx logs when troubleshooting.
- Remember that the Docker group gives powerful access to the server.
- If the EC2 public IP changes, update DuckDNS.
- Do not put real credentials, certificate private keys, or DuckDNS account tokens in this guide.

---

## 15. Explain this deployment in an interview

### Short answer

“I deployed my Streamlit-based AI financial planning application on an AWS EC2 Ubuntu instance. I containerized the Streamlit interface and the separate FastAPI service using Docker and managed them with Docker Compose. I installed Nginx on the EC2 host as a reverse proxy. Nginx routes normal web requests to Streamlit and API requests to FastAPI through localhost-only ports. I connected a free DuckDNS domain to the EC2 public IP and configured HTTPS using Let's Encrypt with Certbot. I also restricted direct public access to the application ports and verified that the application and microphone functionality worked over HTTPS.”

### Common interview questions

**1. Why did you use EC2?**

EC2 provides a virtual server in AWS. It gives us control over the operating system, installed software, Docker containers, networking, and deployment configuration.

**2. Why Docker?**

Docker packages the application and its dependencies into containers. This makes the runtime more consistent and makes it easier to run the application's services.

**3. Why Docker Compose?**

The project has two services: Streamlit and FastAPI. Docker Compose lets us define and start both services together using one YAML file.

**4. Why did you use Nginx?**

Nginx acts as a reverse proxy and the public entry point. It receives browser requests and forwards them to the correct internal service. It also handles the public-facing web configuration and works with Certbot for HTTPS.

**5. What is a reverse proxy?**

A reverse proxy receives a request on behalf of an internal server and forwards it to that server. The user communicates with the proxy rather than directly with the internal application service.

**6. Why did you bind the Docker ports to 127.0.0.1?**

This makes the published ports accessible only from the EC2 host itself. Nginx can connect to them, but users on the internet cannot directly access the Streamlit and FastAPI host ports.

**7. What is the difference between a public and private IP?**

The public IP is used to reach the server from the internet. The private IP is used for communication within the private AWS network.

**8. Why did you use DuckDNS?**

It provided a free subdomain that could point to the EC2 public IP. This gave the application a memorable domain instead of requiring users to remember an IP address.

**9. Why did you need HTTPS?**

HTTPS encrypts communication between the browser and the server and provides a secure browser context. In this project, HTTPS was also necessary for the browser microphone feature to work on the public domain.

**10. What is Let's Encrypt?**

Let's Encrypt is a certificate authority that provides free SSL/TLS certificates. We used Certbot to obtain and install the certificate.

**11. What does Certbot do?**

Certbot obtains the certificate and, using its Nginx plugin, configures Nginx to use it. It can also configure automatic renewal.

**12. Why not expose ports 8501 and 8000 directly?**

Nginx is the intended public entry point. Keeping the application ports bound to localhost reduces the externally exposed attack surface and centralizes public traffic handling.

**13. Does Streamlit call FastAPI in this project?**

No. The Streamlit application currently calls the MCP financial tools directly. FastAPI is a separate REST API entry point that uses the same agent logic. Both services are deployed as separate containers.

**14. How would you troubleshoot if the website stopped working?**

I would check the layers in order:

1. `docker compose ps` to check whether the containers are running.
2. `docker compose logs` to inspect application errors.
3. `curl http://localhost:8501` to test Streamlit locally.
4. `sudo systemctl status nginx` to check Nginx.
5. `sudo nginx -t` to validate Nginx configuration.
6. `getent hosts smart-finance-hub.duckdns.org` to verify DNS.
7. Check the AWS security group for inbound ports 80 and 443.
8. Check the certificate and renewal status with Certbot.

---

## 16. What this deployment includes — and what it does not

This deployment includes:

- An AWS EC2 Ubuntu server.
- Docker and Docker Compose.
- Two application containers: Streamlit and FastAPI.
- Nginx reverse proxy.
- DuckDNS domain.
- Let's Encrypt HTTPS certificate installed using Certbot.
- Loopback-only host port bindings for the application services.
- Manual Git-based code updates.

This deployment does **not** currently include:

- A configured CI/CD pipeline or automatic GitHub Actions deployment.
- An Elastic IP.
- A managed database service.
- A load balancer or multi-instance high-availability setup.
- A separate managed monitoring or alerting platform.

These are possible future improvements, not features that should be claimed as already implemented.

---

## 17. Final deployment checklist

- [x] Create the Ubuntu EC2 instance.
- [x] Configure the security group.
- [x] Connect using SSH and the PEM key.
- [x] Install Docker, Docker Compose, and Git.
- [x] Clone the GitHub repository.
- [x] Create the private `.env` file on EC2.
- [x] Configure Docker Compose services.
- [x] Restrict published application ports to localhost.
- [x] Build and start the containers.
- [x] Install and configure Nginx.
- [x] Verify the domain resolves to the EC2 public IP.
- [x] Obtain and install the Let's Encrypt certificate using Certbot.
- [x] Open the application through HTTPS.
- [x] Verify microphone functionality over HTTPS.

**Live application:** https://smart-finance-hub.duckdns.org

**Repository:** https://github.com/Abhilitcode/amazon-financial-agent

---

*This guide records the deployment process and configuration used for this project. If the EC2 instance, public IP, domain, security group, or application configuration changes, update the relevant values in this guide as well.*
