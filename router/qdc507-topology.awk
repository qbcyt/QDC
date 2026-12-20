# Strict IPv6 expansion and /60 or /64 network membership. No eval or guesses.
function fail(){bad=1;exit 75}
function hexnum(s, i,n,c,p){n=0;for(i=1;i<=length(s);i++){c=tolower(substr(s,i,1));p=index("0123456789abcdef",c);if(!p)return -1;n=n*16+p-1}return n}
function expand(s, a,b,n,m,i,z,left,right,res,t){
 if(s!~/^[0-9a-fA-F:]+$/ || s~/:::/)return ""
 t=s;if(gsub(/::/,"@",t)>1)return "";n=split(t,a,"@");if(n>2)return ""
 if(n==1){m=split(s,b,":");if(m!=8)return "";res="";for(i=1;i<=8;i++){if(length(b[i])<1||length(b[i])>4)return "";z=hexnum(b[i]);if(z<0)return "";res=res sprintf("%04x",z)}return res}
 left=a[1];right=a[2];n=(left==""?0:split(left,a,":"));m=(right==""?0:split(right,b,":"));if(n+m>=8)return ""
 res="";for(i=1;i<=n;i++){if(length(a[i])<1||length(a[i])>4)return "";z=hexnum(a[i]);if(z<0)return "";res=res sprintf("%04x",z)}
 for(i=1;i<=8-n-m;i++)res=res "0000"
 for(i=1;i<=m;i++){if(length(b[i])<1||length(b[i])>4)return "";z=hexnum(b[i]);if(z<0)return "";res=res sprintf("%04x",z)}return res
}
function format(s, i,r){r="";for(i=1;i<=8;i++)r=r (i==1?"":":") substr(s,4*i-3,4);return r}
BEGIN{vm=expand(published);if(vm==""||hexnum(substr(vm,1,4))<8192||hexnum(substr(vm,1,4))>16383||length(suffix)!=8||substr(vm,25)!=tolower(suffix))fail();matched=0}
! /deprecated|tentative|dadfailed/ {
 n=split($4,a,"/");if(n!=2 || (a[2]!="60"&&a[2]!="64"))next
 addr=expand(a[1]);if(addr==""||hexnum(substr(addr,1,4))<8192||hexnum(substr(addr,1,4))>16383)next
 bits=a[2]+0;k=bits/4
 if(substr(addr,1,k)==substr(vm,1,k)){matched++;net=substr(addr,1,k);for(i=k+1;i<=32;i++)net=net "0";chosen=net;mask=bits}
}
END{if(bad||matched!=1)exit 75;print format(vm),"-",format(chosen)"/"mask}
